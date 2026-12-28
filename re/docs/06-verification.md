# 06 · 验证方法论与证据体系

逆向复原最容易陷入“行为看起来像就当做完了”的误区。本仓库对每一项技术结论强制标注证据等级，并以真二进制、真报文和真机运行输出作为唯一裁判，而非依赖自写断言。

## 1. 四档证据分级

仓库内所有文档与攻略手册统一使用以下四档证据等级：

| 档位 | 定义 | 合格证据示例 |
|---|---|---|
| **逐位** | 针对明确输入与字段，直接与原版常量、执行结果或真实报文逐位或逐字节核对 | `.rodata` 的 8 字节常量与实现位型相同、Unicorn 直调结果 `f64::to_bits()` 一致、协议报文逐字节匹配。仅有自写断言通过不能据此定档。 |
| **观测** | 能指到具体反汇编地址、结构体偏移、真实抓包统计或真机渲染帧 | 指针槽 `0x9bac98` 调用链、401 份回放统计、frida 运行时轨迹、真机像素对比 |
| **推断** | 有间接证据支撑但尚未闭环，**必须写清缺失的证据** | 未经运行时验证的控制流推测、依赖地址顺序配对的同构注册胶水 |
| **未知** | 当前缺乏有效证据 | 无 `Location` 锚点的匿名函数真名、未触发过的边界分支 |

> **核心纪律**：`cargo test` 与客户端 `selftest` 属于**回归保护**，不构成复原证据；测试断言由实现者编写，只能证明“改动未破坏既有行为”，不能证明“与原版一致”。玩家口述与社区经验属于**线索**，可用于指导排查方向，不能直接作为结论证据。

## 2. 验证手段谱系与选择顺序

面对不同层级的逆向问题，按成本从低到高、确定性从强到弱选用以下四类工具：

1. **静态反汇编与重定位解析**（capstone / Ghidra 12.1.4 / `re/tools/addr_probe.py` / `re/tools/ptr_slots.py`）：
   - 函数边界统一采用 Ghidra 函数表（13,503 条，其中 13,263 条位于 `.text`；早期 `.eh_frame` 导出的 13,430 条记录因 `0x3b` datarel 编码解析错误已作废）。
   - 地址统一使用 **ELF vaddr（= RVA）**。Ghidra/REA 反编译文本中的 `FUN_` / `_DAT_` 地址等于 `vaddr + 0x100000`，换回本仓库地址时减去 `0x100000`。
   - 查找函数调用者时不能只看 `call rel32`：Rust 的 `dyn Trait`、闭包与 gdext 引擎 API 大量经 `.data.rel.ro` GOT 槽（`call *0x…(%rip)`）间接派发，必须结合 `.rela.dyn` 的 `R_X86_64_RELATIVE` 与 `re/tools/ptr_slots.py` 补查。
2. **指令级模拟（unicorn oracle）**：
   - 将原版 `.so` 映射进 unicorn，hook `__rust_alloc`/`memcpy`/`getrandom` 等少量外部符号后直接调用原版纯函数（如解析 `0x4ed670`、求值 `0x4eb9d0`、采样 `0x3c2530`、光栅化 `0x3f11e0`）。
   - **数学库导入**要同时对齐函数和 ELF 版本。`log(0)` 在 Python 中会抛异常，原版系统库返回 `-inf`。在本机 `log(-2.5)` 的 NaN 符号位还取决于 `GLIBC_2.2.5` 或默认版本。Unicorn 的双 NaN 差异与这个问题分开记录，见 §14。
3. **活体运行时观测（frida 注入与真游戏 harness）**：
   - 适用于无法纯函数隔离的内部状态机（如回放时钟、掩膜生命周期、音效触发、AI 25 s 墙钟与 ChaCha 随机流）。
   - frida 下断地址为 `module_base + ELF_vaddr`。
4. **真机画面采集与抓包对拍**：
   - 通过 `re/tools/frame_capture.py` 与 `re/tools/frame_diff.py` 对比原版二进制与我方客户端在同输入/同 tick 下的渲染帧；通过实连官服或本地 TCP 捕获真实协议帧。

## 3. 核心算法逐位验收

核心纯算法均已与原版机器码完成逐位对拍，真值夹具保存在 `fixtures/` 中，可通过上游对拍脚本或离线校验脚本复现：

| 模块 / 能力 | 真值来源与规模 | 结论 |
|---|---|---|
| 函数解析器（`0x4ed670`） | `fixtures/parse_matrix_truth.tsv` 的 7,106 例构造矩阵，另以 `--real-all` 读取 16,821 条真实回放去重原文 | 两组词元均全部一致（逐位） |
| 表达式求值器（`0x4eb9d0`） | `fixtures/eval.tsv` 70 例，矩阵 49,742 槽，语料 117,747 槽 | 直接运行 Linux x86-64 ELF 全部一致。Unicorn 在矩阵有 7 个 NaN 符号位差 |
| `to_text`（`0x4ec160`） | 1,032 例对照 | 1,032/1,032 逐字符一致（逐位） |
| 等弦长采样器（`0x3c2530`） | `fixtures/path.tsv` 224 条，另有 §39 双平台求值输入与点列 | 逐点逐位一致。旧记录 `step=49.99` 的情形以 `y0=0` 复测一致，原脚本未保留 |
| 障碍光栅化与点测（`0x3f11e0`/`0x3f15b0`） | unicorn 直调 + 300 随机点 + 15 组装配模拟 | 掩膜逐字节一致，命中序号全一致（逐位） |
| 关卡随机生成（ChaCha12 + ziggurat） | 注入真机捕获的 ChaCha 状态重放 | 13/13 障碍坐标与半径逐位预测一致（逐位） |

复跑核心解析/求值回归（离线、无需 unicorn）：

```bash
$PWD/.reference/venv/bin/python re/tools/parse_matrix.py --ours
$PWD/.reference/venv/bin/python re/tools/parse_matrix.py --check-truth
```

## 4. 两把尺子与三轴回放对拍

端到端行为验证必须在 `.reference/replays/gw2-replays-snapshot/replays`（401 份冻结回放，目录共 403 条目含 `MANIFEST.tsv` 与 `SHA256SUMS`）上按三条驱动轴分别测量与汇报：

| 驱动轴 | 对应实现 | 命令 |
|---|---|---|
| `fire` | 单发调用 `Match::fire`，多发调用 `fire_batch`，跟随函数模式 | `replay_attrib --drive fire --policy default` |
| `batch` | 整批调用 `Match::fire_batch` | `replay_attrib --drive batch --policy default` |
| `batch_conv` | 收敛层 `ConvPredictor::fire_batch` | `batch_conv --policy strict --drive batch` |

权威基线与逐文件 SHA-256 登记在 `fixtures/guardrails.json`。〔观测〕当前三轴各 1080 个非空批，内容命中 `fire 652 / batch 652 / batch_conv 652`，事件种类序列各为 `1080/1080`。延迟死亡 `fire` 与 `batch` 各 `368/380`，`batch_conv` 为 `348/380`。挖洞点各 `207/294`。口径与复算见[§64](#64-实体移除与死亡排期)。

**离线回放的适用范围**

- 〔观测〕`fire` 的 428 批字段差异按 `re/tools/bit_exact_attrib.py` 优先级可复算。分桶描述输出差异，不能单凭它确定根因。
- 〔未知〕此前按 433 批失败划分的 211 / 210 / 12 不能推导固定上限。`869/1080` 作为硬上界的说法已撤回，见 [C-13](CONFLICTS.md)。早期实测仍保留当时版本的数字。
- 严禁向冻结快照目录添加新样本，否则三轴基线全部不可比。

## 5. 客户端视觉帧对拍口径

客户端视觉验收用于**定位我方代码与原版的差异**（历史上曾借此发现底栏最小高度 96 vs 98、`update_sprite` 漏乘 `k`、`EndGamePopUp` 死分支等源码级缺陷），采用三层判据：

| 层级 | 定义 | 要求 |
|---|---|---|
| **L1** | 屏存在、节点结构与可见性正确 | 必须全通过 |
| **L2** | 宏观色块/布局区域差异（排除抗锯齿与细微栅格化） | 要求为 0 块 |
| **L3** | 逐像素全等（`max\|Δch\| ≤ 8`） | 静态无动态字屏可达成 0 px；字体栅格化与相位抖动屏不强追 |

采集陷阱与当前结果：
- 采集回放流（`--flow replay`）必须携带 `--seed-replays` 与 tick 停帧计划，否则两侧均停在空列表黑屏，会产生虚假的 `0 px` 差异。
- 当前实测：`menu`、`replay_lobby`、`player_skins` 为 `0 px`；`replay_play`、`replay_end` 为 `856 px (0.0384%)` 且 L2 为 0；`campaign`、`level_popup` 为 `0.172%` / `0.101%`（仅字体栅格化差异）；断线拆场态差异已收敛至 `1,140 px (0.051%)` 且 L2 为 0。

## 6. 跨架构与跨平台验证

- **Linux x86-64 vs Android arm64**：在 175 组跨架构数值核心对拍中，168 组逐位相同，其余 7 组仅差 `NaN` 符号位；7 张核心常量表中有 5 张逐字节相同（详见 [19-android.md](19-android.md)）。
- **Windows 2.0.60 DLL（PE32+）**：仓库吸收了 PR #1 的证据层（10 个 probe 与 16 份真值/静态锚夹具）。在 Linux 本机使用 `re/tools/windows_pe_check.py` 独立复核的结果：298 条 `(rva, bytes)` 静态指令锚逐字节全中；30,106 行数学真值中 18,422 行经 unicorn 逐位匹配（0 diff），另有 3,834 行经 x87 超越单元、7,850 行经 `msvcrt.dll` IAT 跳板。§41、§137 在 Wine 和 Windows 11 客体内直接执行全部 30,106 个输入，同进程对照和历史真机结果分别统计，见 [CONFLICTS.md](CONFLICTS.md) C-12。

## 7. 函数级与模块级覆盖率校验

仓库按 `AGENTS.md` §5 同步重生成四组派生台账：模块矩阵、函数覆盖、分母外函数与 impl 审计。下列清单另含函数边界审计及证据索引：

1. `docs/coverage-matrix.tsv` 与 `docs/149-coverage-matrix.md`：模块级覆盖矩阵（82 个原版模块，由 `re/tools/coverage_matrix.py` 生成与校验）。
2. `fixtures/function_coverage.tsv`：函数级覆盖率台账（分母 527，区分 `F1/F2/F3/F4` 与 `na:*`，由 `re/tools/function_coverage.py --check` 校验 C1/C2/C3 不变式）。
3. `fixtures/boundary_audit.tsv`：函数边界与模块硬归属台账（527 行，`match 441 / multi 86 / mismatch 0`，由 `re/tools/boundary_audit.py --check` 校验）。配合 **R0 FDE 起点闸门**：527 条中 523 条为 `.eh_frame` FDE 起点，仅 4 条非 FDE 起点（2 条由独立符号锚豁免，另 2 条 `0x4eb94b`/`0x4ebb68` 实为 `evaluate_token`/`evaluate_recursive` 函数体内地址，不计为独立函数）。
4. `fixtures/denom_outside.tsv`：Android 无项目行号的源码组台账（133 组 / 195 条机器码，见 §247，由 `re/tools/global_triage.py --denom-outside --check-ledger` 校验）。
5. `fixtures/impl_mismatch*.{tsv,txt}`：F1 地址指认的 impl 与落点审计，由 `python3 re/tools/impl_audit.py` 重生成；`--check` 只读比较三份产物。
6. `fixtures/evidence_index.tsv`：由历史 185 节 `docs/06-verification.md`（提交 `61c122f`）抽取的机器可读证据索引表，保留全部历史节号、关联反汇编地址与夹具指针，便于查阅原始轮次取证位置而不污染正文可读性。

> **防止假抬**：地址注释只提供候选，人工否决见 `re/tools/function_coverage.py` 的 `ADDR_MANUAL`。已知缺失记 F3，合并/片段模型记 F2；`ADDR_TARGETS` 对重名引用指定已复核函数体，落点失效时硬失败。审计必须复用覆盖表选中的真实落点，不能再次取首条地址提及。回归检查：`python3 re/tools/test_batch4_accounting.py`。

换队闭包 `0x4c5b50` 的新增外部验收可用 `.reference/venv/bin/python re/tools/entry_change_team_oracle.py --check` 复跑：在 Unicorn 中执行原版机器码，只截获 `add_event` 的输入与 panic 入口，18 组覆盖可选客户端、载荷位型、两级借用冲突和正常借用归还。Rust 回归入口为 `cargo test --offline --test setup_control_truth --test entry_change_team`。〔观测〕此探针只投影涉及借用和队列的字段，不检验 panic 展开。注册与客户端队列见[§66](#66-准备页请求与按钮闭包入口)。

## 8. 两类非确定性与可验证边界

并非所有行为都能在跨进程间做到逐字节复现，本仓库将不可复现行为明确分为两类：

- **A 类（缺一份未捕获的熵，原理上可复现）**：回合出场顺序、开局广播批内顺序源于 `HashMap` 随机哈希种子。固定 `getrandom` 的 16 字节与 ChaCha 种子后，跨进程可实现 345/370 帧逐字节一致（详见 [12-rng.md](12-rng.md)）。
- **B 类（本质不由输入决定，不可复现）**：AI 25 秒墙钟截断、多客户端网络到达竞态、GPU 光栅化微差。这类行为只定退化验证口径，不追求全局逐字节等价。
- **物理不可得范围**：客户端二进制中不包含远程服务端撮合/Broker 逻辑，资源包内不包含原始 `.svg` 工程文件（注：玩家段位实为本地 `user://campaign.save` 战役进度经 `RankRequest`(66) 同步，详见 [10-campaign.md](10-campaign.md)）。

## 9. 复核与防错纪律

在引用任何数据、提交复核结论或合并分支时，需遵守以下通用判据：

1. **报数三要素**：任何进度或对拍数字必须附带**驱动轴 / 口径 / 可复跑命令**；绝不混用不同分母，绝不把反事实预测（“若改 X 则达到 Y”）写成已达成结果。
2. **输入与输出红线**：运行时抓取的数据只能作为双方共同输入，禁止将抓到的原版输出反塞进计算链当作断言。
3. **正对照与全局闸门**：凡给出“零调用 / 无写入者 / 无冲突”的负结论，必须先用已知阳性案例验证扫描工具有效；单射或去重检查必须在全局而非分片内执行，并配备能触发报错的人工负对照用例。
4. **预注册与防泄漏**：统计或匹配实验（如结构指纹调参）的配置与选择规则须先定后测，引用留出半的预注册结果（如 76.4%），不拿并列桶最高值当 headline；凡由真值定义本身派生的特征（如 `Location` 文件名）必须先消融去泄漏。
5. **基址与边界陷阱**：区分 `0x7fff_ffff_ffff_ffff`（`isize::MAX`）与 `0x8000_0000_0000_0000`（`2^63`）在 `add`/`lea` 计算事件 tag 时的差 1 陷阱；解析器复核必须跳过无主 `)`，避免照搬旧脚本截断逻辑。
6. **文档冲突裁决顺序**：当多份文档说法冲突时，按证据硬度排序取更硬一方（`逐位 > 观测 > 代码与自动生成台账 > 散文描述`）；若证据不足以裁决，统一登记至 [CONFLICTS.md](CONFLICTS.md)。

## 10. 函数历史、事件派发与场景查找

验证 Linux 2.0.60 的 `libgraphwarrust.so`，SHA-256 为 `9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187`。`re/tools/linux_oracle.py` 校验散列以及阳性重定位 `0x9bac98 → 0x3c2530`。命令从仓库根执行，调试库需保留 Rust 符号。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home"
export CARGO_TARGET_DIR="$CARGO_HOME/target"
cargo build --offline --features gdext-bindings
P=.reference/venv/bin/python
"$P" re/tools/function_manager_oracle.py --check
"$P" re/tools/weak_caller_oracle.py --check
"$P" re/tools/graphwar_nodes_oracle.py --check --library "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so"
"$P" re/tools/graphwar_button_oracle.py --check
"$P" re/tools/long_press_oracle.py --check
cargo test --offline --test function_manager_truth --test weak_caller --test graphwar_nodes --test graphwar_button --test graphwar_long_press_animation
cargo test --offline --test wave4_slice3a_truth live_replay_history -- --nocapture
python3 re/tools/test_batch4_accounting.py
```

### 10.1 发布顺序与记录条件

〔观测〕原版 `0x5236e0` 构造函数管理器。`0x456165..0x4561db` 写入以士兵 ID 为键的表。桶宽 120 B，值从桶内 `+8` 起算。112 B 的值依次有 token、原文、修正文本、点列、更新 tick 与激活 tick，偏移为 `0/24/48/72/96/104`。下表中的发布位置是调用地址。

| 方法 | 发布位置 | 顺序与空值 |
|---|---|---|
| `set_function 0x455e30` | `0x45638f`，35 | 先从 TickManager 取时间，先写表后发原文、修正文本、士兵 ID |
| `set_function_active_tick 0x456b80` | `0x456ce1`，36 | 先写入表，值为 None 时不发 |
| `set_function_points 0x456810` | `0x4569e1`，37 | 有点时先发首点 x/y、末点 x 和士兵 ID，再替换点列。None 与空列都替换，均不发 |

〔逐位〕`fixtures/function_manager_truth.jsonl` 的 81 步记录核验上述载荷、token、点坐标及 `0x455a40` 淡出结果。`0x456df0` 与 `0x456f80` 都要求当前 tick 严格大于激活 tick，`30 × 差值` 按 u32 回绕，分别与点数加 1800、点数比较。另核验 `0x455b60` 和 `0x4565f0` 的读取。比较范围为夹具中的字段，分配地址及哈希桶顺序未作逐字节比较。

〔观测〕事件经 `add_event 0x3d3530` 入队，`send_buffer 0x3d3410` 只把暂存克隆入主队。`subscribe_to_event 0x3d38f0` 用 `0x3d4e15` 的原子自增旧值分配编号。`process_events 0x3d3630` 先归还队列的 RefCell 借用，再遍历外表对应的内表。两层桶宽为 56 B / 24 B。Windows `0x1800813d0` 的析构符号给出 `Box<dyn FnMut(&GraphwarEvent)>`。外表键宽 8 字节，当前 Rust 表达与各端投递复核见[§109](#109-订阅键与回调投递)。原子内存序选 Relaxed 为〔推断〕。这些观测不能确定同桶回调间的固定顺序。

〔观测〕`0x3f10a0` 订阅 tag 35。由事件泵实际执行 `0x3f1080 → 0x3d2520 → 0x3f0e40`，81 步累计追加 9 条。容器注册和查询使用原版机器码，tick、哈希种子、士兵表输入和外部运行库使用替身。真实回放另由独立 JSON 解析重建士兵归属表，逐条核对历史及回退后的状态。见 [16-client.md](16-client.md) §32.4。

### 10.2 泛型实例与引擎边界

- 〔观测〕`0x3d10e0..0x3d3410` 内有 39 个独立 FDE，分别执行 `WeakCaller::call`（23）与 `call_0`（16）。用空句柄、已失效对象、末个弱引用、共享借用、独占借用及有效对象复验转发与回收。`0x3d22a0` 直接写相对对象偏移 139。两条大厅闭包另外执行到按钮与清表的引擎边界。入口与注册者的对应及复原端边界见[§70](#70-弱引用回调的类型与生命周期)。
- 〔观测〕`graphwar_nodes_oracle.py` 用真实注册名、场景树查找和模拟引擎接口验证 11 个入口与 18 个递归实例。`--library` 比较 29 对方法名和目标类型。单态化的数目与 Rust 源函数数目分开统计。七个 `na:other` 历史排除项的裁决见[验证 §364](#364-节点查询的七个历史排除项)。
- 〔观测〕按钮的 6 个入口实际运行，时钟、信号、借用及重绘为桩。`long_press_oracle.py` 另执行 `0x4d8100` 的空闲、四个解包失败与 21 个绘制样本。两次弧线调用的非 NaN 参数逐位比较，零高度产生的 NaN 仅核验类别。场景检查见 `client/tools/signal_classes_check.gd` 和 `client/tools/draw_classes_check.gd`。详见 [客户端文档](16-client.md) 的按钮与场景树查找两节。

## 11. 容器、障碍、采样和整轮关卡生成

### 11.1 原版执行范围

- 〔观测〕`module_container_oracle.py` 在 Linux x86-64、Android arm64 两份原版各执行 25 个添加与替换、23 个直接查找、20 个弱容器查找入口。逐次检查引用计数、替换后旧句柄、查无类型、类型不符与容器失效。`fixtures/module_container_truth.jsonl` 每行一种模块。`get_module_wk` 的成功结果持有模块强引用。弱容器、借用守卫和模块的生命期分别核验。
- 〔逐位〕`obstacle_manager_oracle.py` 从 `0x3f2360` 真实构造，包含订阅、排队与事件泵。42 步逐次比较状态、事件载荷和查询。设置 `GW2_ORACLE_PYTHON` 额外通过管道逐字节比较 42 × 600,000 B 全图。未设置时只用文本夹具的摘要与字段。细节见 [08-plane.md](08-plane.md) §3–4。
- 〔逐位〕`normal_oracle.py` 检查 `0x4625b0` 所读两张表共 514 项，并比较 1,035 个指定输入流下的返回位型与耗字数。`level_generator_oracle.py` 比较 `0x465a70` 的 19 组布点与 `0x466d20` 的 3 轮关卡生成，覆盖候选坐标、探针顺序、失败返回值、路径表或暂存队列、最终载荷。默认流程执行 `0x4661a0 → 0x467530`。另外两轮用规定第 3、6 次通过的验收替身单独观测重试行为。见 [11-levelgen.md](11-levelgen.md) §3–4。
- 〔观测〕以上测试固定散列种子或注入已知表项，随机字由 `0x47f700` 边界提供，运行库的分配、锁和超越函数由宿主或模拟器提供。没有比对分配地址和跨进程桶序。〔未知〕其他宿主的 libm 末位及所有战役验收闭包的等价性。

### 11.2 复跑

从仓库根目录按 [00-status.md](00-status.md) §3 设置 Cargo 环境。原版执行需要本机的参考文件，只提交文本结果。

```bash
for name in module_container function_manager normal obstacle_manager level_generator
do
    .reference/venv/bin/python "tools/${name}_oracle.py" --check || exit 1
done
cargo test --offline --test normal_truth --test graphwar_module_container --test level_generation_flow_truth --test obstacle_manager_truth
cargo test --offline --lib graphwar_level_generator
GW2_ORACLE_PYTHON="$PWD/.reference/venv/bin/python" cargo test --offline --test obstacle_manager_truth
cargo test --offline --test wave4_slice3a_truth replay_tick_consumes
cargo test --release --offline --test server_match -- --ignored --nocapture search_ai_seed
```

最后两条用于检查回放接线与选择能完局的回归用例。原版采样器的判据只取自机器码，测试种子不参与推定算法。

## 12. 视角、平面回调与障碍纹理

连续入队、共享掩码与优化玩家库的逐次上传见[§245](#245-节点所在模块与障碍局部更新)。引擎回读的双端对照与异常重试见[§297](#297-棋盘绘制与障碍纹理回读)。

- 〔逐位〕`re/tools/draw_util_oracle.py` 执行 Linux `0x4be6e0`，验证空客户端及 170 组本地名册、电脑、队伍和行动者组合。使用原版容器与队伍、回合方法。本地 ID 和电脑键由探针写入，哈希种子固定。
- 〔观测〕`re/tools/plane_oracle.py` 执行 `0x4b7a70`、后端订阅、障碍管理器、事件派发、平面回调和 `0x4b83f0`，记录 7 组各 7 帧的尺寸同步、回调顺序、调用点、矩形与镜像。Godot 对象查找及绘制器调用由桩截获。另有 35 组 `0x4be3e0` 输入核对整数角点与异常位置。
- 〔逐位〕`re/tools/obstacle_drawer_oracle.py` 另执行 `0x3ee190`。16 组输入覆盖首次编码、两种镜像、闭区间两端、反向角点、空交集与精灵缺席。记录原版索引、字节及可见变换的 f32 位模式。首次用 256 字节缩小掩膜穷举单字节映射，后续使用完整 600,000 字节掩膜。截点在引擎建图入口，整帧渲染结果仍属〔未知〕。

```bash
.reference/venv/bin/python re/tools/draw_util_oracle.py --check
.reference/venv/bin/python re/tools/plane_oracle.py --check
.reference/venv/bin/python re/tools/obstacle_drawer_oracle.py --check
cargo test --offline --test plane_manager_truth --test plane_drawers_slice2_truth
cargo test --offline --test wave4_slice3a_truth replay_tick_consumes
```

重建端另用带渲染器的 Godot 回读纹理。先改变两个区域，只提交第一个矩形，检查另一处仍透明。再分别提交挖洞和第二个区域。此检查验证桥接和纹理更新，不能替代原版帧。需先按 [16-client.md](16-client.md) 的步骤部署本轮动态库。

```bash
GODOT="$PWD/.reference/godot/Godot_v4.7.2-stable_linux.x86_64"
LIBGL_ALWAYS_SOFTWARE=1 xvfb-run -a -s "-screen 0 1280x720x24 -nolisten tcp" "$GODOT" --display-driver x11 --rendering-method gl_compatibility --audio-driver Dummy --path client --script res://tools/obstacle_drawer_check.gd
```

## 13. 开局、回合与单位归属

〔观测〕`re/tools/turn_manager_oracle.py` 使用 Linux 原版队列、事件泵、模块容器、生命表、时钟、模式和回合管理器。时钟返回值、哈希键、玩家与士兵两张输入表及线程随机数缓冲由驱动提供。原版执行 `0x46f690`、`0x463da0` 以及相应 getter，记录进入换人前后的出场表、每个玩家的名单和游标、实际判活序列、倒计时的两个原始字及队列载荷。详见 [14-turn.md](14-turn.md) §2.1–2.2。两端固定相同回合表键的复核见[§242](#242-轮转时的生命查询和回合借用)。

| 夹具 | 直接执行的范围 | 比较范围 |
|---|---|---|
| `turn_manager_truth.jsonl` | 两种模式各 10 组，每组 6 次换人，另有 7 组截止标志和 2 组不同哈希键的重播 | 顺序模式逐项比对。同时模式按玩家检查每次判活和结果，另核对本进程的实际桶序。重播允许两组回调换位 |
| `turn_start_truth.jsonl` | 14 组输入，17 次开局，含连续启动、人数不等、没有单位的玩家、固定洗牌只改旋转量 | 固定原版输入桶序和随机字，核对实际消耗、轮转及计时。无顺序歧义的单人场景另经真实服务端宿主核对到 30 为止的队列 |
| `soldier_manager_truth.jsonl` | 7 组增删操作分别执行 Linux 与 Android 机器码 | 每步核对整表重播、各 owner 的返回向量与级联删除。Linux 入口内联，建表只调用其 `0x442330` 插入，Android `0x49d2fc` 另核对插入时发出的 15 |

〔未知〕未控制的真实房间中每个哈希表的随机键与线程随机源消费位置。这里没有验证缺队伍的异常房间、全部回调的跨进程固定顺序或整局网络时钟。当时复原端有无进展就退出的分支。人工缺队伍的后续对照见[§365](#365-开局时玩家缺少队伍)。

```bash
.reference/venv/bin/python re/tools/turn_manager_oracle.py --check
.reference/venv/bin/python re/tools/soldier_manager_oracle.py --check
cargo test --offline --test turn_manager_truth --test graphwar_soldier_manager
cargo test --offline --test gsm_c2s_e2e_truth --test c01_c07_timing_truth
```

## 14. 公式分词、中缀改写与递归求值

`re/tools/math_function_oracle.py --check` 在 Linux 与 Android 两份原版 ELF 中，从 `MathFunction::new` 同时记录每次片段调用的输入、返回值、转换器入口和最终前缀。再直接调用片段构造与递归求值。两份原版先交叉比对，随后和 `fixtures/math_function_truth.jsonl` 对比。

- **[逐位]** 77 字节正则、42 个直接片段、81 条完整输入（覆盖可达原始 tag 的 361 种相邻组合），逐项比较 tag 与常量的 f64 位。算子的未初始化字节不计入。
- **[逐位 / 观测]** 26 组求值游标，包括从子树中间开始、缺操作数、越过结尾。4 组非法括号停止在 panic 调用前，核对游标和指令分支，未对拍展开栈与错误文本。
- **[推断 / 未知]** `0x4eb920` 与 `0x4eb9d0` 的跳表采用相同的常量算子语义，复原代码共用 `evaluate_token`。无法凭内联指令确定原始参数列表和 regex 的补丁版本。两处 Ghidra 切分仍按 `na:ghidra-split` 处理。
- 复跑原版与 Rust 的命令、括号和补零例子见 [03-function-language.md](03-function-language.md) §3 与 §7。

**[逐位]** 本机 CPU 直调由 `.reference/venv/bin/python re/tools/math_function_native.py --check` 复跑，7,106 个构造式和 16,821 条真实语料的词元、常量与 167,489 个求值结果无差异。`eval_oracle.py` 解析原版 `GLIBC_2.2.5` 导入后重新运行上游 Unicorn，`parse_matrix_truth.tsv` 中 108 行共 177 处修正，仅涉及 NaN 的符号。`--check-original` 用原版输出逐字节核验整份 TSV，`--check-truth` 另报 7 个已定位的模拟器差异。明细见 [03-function-language.md](03-function-language.md) §7.2。

## 15. AI 结算与评分

`re/tools/evolutionator_oracle.py` 校验 Linux ELF 哈希和 `0x9bac98 → 0x3c2530` 阳性槽，使用原版 `0x47dec0` 构造固定桶序的管理器表。执行 `0x51eb90` 后检查原表与副本地址、掩膜所有权、配置初值和共享指针。评分从 `0x51a750` 进入，原版游戏函数全部保留。多人用例直接进入 `0x3c2bc0`，避免评分入口清除其他射手的函数。

- **[逐位]** 71 个局面中，59 个穿过完整评分入口，12 个检查同时回合。按实际结果对拍评分四字段、命中编号与下标、未命中距离、受阻坐标和穿障计数。相切与圆内样本的纵坐标只差一位。只有带浮点意义的字段以 f64 位型比较。
- **[观测]** 路径使用点数和小端 `(x,y)` 字节流的 FNV-1a 64 摘要，挖洞样本还比较处理后掩膜摘要。验收时先按原件遍历顺序把实体放进测试用位置表，并在其他表中使用相同的编号映射。求解后只把编号还原，保留事件顺序并核对每条路径的方向。反例见 [§240](#240-射击计算器和路径结果)。未比较堆地址、未初始化填充和分配容量。
- **[逐位]** `re/tools/score_truth.py` 保留 22 条合成记录，仅在这一组替换 `0x3c2bc0` 来检查聚合公式。另读取历史 TSV 的 17 组局面输入，在原版执行解析、求值以及两次完整评分，分别核对原序列与添加普通模式偏移后的返回值。`S15` 同时交换双方队号以表达指定方向，`S11` 直接省去未分配队伍的条目。
- **[观测]** 旧 `fixtures/score_truth.tsv` 由 Rust 点列和人工事件驱动，曾把命中又拼成距离项。它和 `score_truth_synth.tsv` 由 Windows 取证记录锁定，保留原字节。新脚本按原采集时的 CRLF 验证两份指纹，完整局面的裁判改用 `fixtures/score_scenarios.tsv`。只在重新取证时使用 `--write`。
- **[未知]** 以上未验证整个进化线程的随机流、计时中断或跨平台浮点极值。见 [13-ai.md §3](13-ai.md#3-适应度评分公式)。

```bash
.reference/venv/bin/python re/tools/evolutionator_oracle.py --check
.reference/venv/bin/python re/tools/score_truth.py --check
cargo test --offline --test evolutionator_truth --test ai_complexity_c03_truth --test ai_explain
cargo test --offline --lib both_wire_teams_generate_scored_paths
cargo test --offline --test server_match
```

## 16. 电脑玩家与线程收件

- **[逐位]** `fixtures/computer_player_truth.jsonl` 是 52 步连续操作后的可见字段。执行 Linux `0x47a720` 和 `0x478fc0`，由 `0x3d3630` 派发三个原版闭包。名字由固定的 32 个熵字节产生，记录 `0x4790fe` 的完整随机字。原版模块容器返回七份依赖。用 600000 字节的非均匀掩膜检查线程取得独立副本，并检查另五个数据引用的身份。
- **[观测]** `0x438d20` 和 `0x43aa80` 的系统线程建立及等待由探针接管。延迟结果通过原版 `0x3f27d0` 发送，`0x3f99e0` 接收，仍由原版格式化、排队和清理。比较首个体、整个种群、穿障碍标志、运行中的士兵 ID 及发出的每个请求。测试包含拒收迟到结果和替换同一玩家记录。
- **[观测]** 附加两次执行捕获的 `0x438780` 闭包，原版线程体 `0x47a300` 实际构造进化器、搜索、发送并由 Tick 收件。使用已存在的空公式、代数 1、精英数 10、每槽 5、限制 5。固定单调时钟，沿用建档消耗一个 u64 后的 TLS。两种模式分别经过 `0x51b440` 和 `0x51d080`。这两个样本可复核调用次数和返回值，不能证明整个 Rust 搜索随机流一致。
- **[未知]** 操作系统调度对并发结果顺序和超时的影响。Rust 回环测试验证同一连接的一名真人和两名电脑玩家都能完成同时回合，回放禁用工作线程。它不参与原版证据计数。

```bash
.reference/venv/bin/python re/tools/computer_player_oracle.py --check
cargo test --offline --test computer_player_truth --test graphwar_computer_player_manager
cargo test --offline --features gdext-bindings --test wave4_slice3a_truth live_bot_turns
```

## 17. 电脑玩家的完整搜索

- **[逐位]** `re/tools/ai_gen_parity.py` 直接调用 Linux 四个随机化入口。`fixtures/ai_gen_parity.tsv` 的 67 组均比对词元标签和常数位型，包含 40 组 `0x4ee3a0` 子代。非 Const 的载荷无初始化保证。
- **[逐位]** `re/tools/evolution_search_oracle.py` 从 §16 的原版捕获块恢复 `0x438780`，经 `0x47a300`、`0x51eb90` 进入 `0x51b440` 或 `0x51d080`，读取全部八处调用点送入 `0x51a750` 的临时公式、步长和返回的 24 B 四元组。再从 `0x3f27d0` 取得完整的有序返回种群。普通模式 19 组、946 次评分、121 个返回个体，微分方程模式 11 组、306 次评分、11 个返回个体。用例、结论和边界见 [13-ai.md §4](13-ai.md#4-代际动力学两阶段评分与时间预算)。
- **[逐位]** 普通模式所有偏移量另用同一 Linux ELF 的 `0x4eb9d0` 在 x86-64 CPU 上复算。`large` 的零基序号 158 在 `0x4ebb48 addsd xmm5,xmm3` 遇到相反符号的两个 NaN。真 CPU 得 `fff8000000000000`，Unicorn 得 `7ff8000000000000`。夹具保留原始轨迹，`cpu_offsets` 单列真机值。测试逐位要求真机结果，脚本遇到其他差异即失败。
- **[观测]** 受控输入包括线程时钟、熵、初始公式、前一轮种群、位置和障碍。模拟线程沿用建档后的 TLS，先核对名字消耗的首个 u64。探针记录每次评分时消耗的 u32 字数，Rust 对外提供 u64 并缓存高半字，检查累计读数为 `ceil(words/2)`。精确 25 秒仍进一代，多 1 ns 直接返回。单独探针把零代空种群送回 Tick，停在 `0x925410` 的解包失败入口，验证源码位置。
- **[未知]** 实际机器为新线程分配的熵和完成时间。这里未对拍自然对局的全部提交，也未比较 Android 与 Windows 的多代随机序列。Rust 解释报告沿用相同的单代循环，仅作复算辅助。

`--check` 需要工作区指定的 Linux x86-64 原版库和 glibc。比较前先核验库的 SHA-256。

```bash
.reference/venv/bin/python re/tools/ai_gen_parity.py --out /tmp/gw2-ai-gen.tsv && cmp /tmp/gw2-ai-gen.tsv re/fixtures/ai_gen_parity.tsv
.reference/venv/bin/python re/tools/evolution_search_oracle.py --check
cargo test --offline --lib token_stream_matches_the_binary_for_an_injected_key
cargo test --offline --test evolution_search_truth --test computer_player_truth --test ai_complexity_c03_truth --test ai_explain
cargo test --offline --release --test evolution_search_truth
```

## 18. 生命、队伍与工作线程快照

- **[观测]** `re/tools/life_team_oracle.py` 校验 Linux 2.0.60 的 SHA-256 后运行 `0x3c1fc0` 和 `0x454790`。事件泵 `0x3d3630` 派发 5、14、0。队伍管理器的两个虚表回调为 `0x3c1fa0 / 0x3c1f80`。生命管理器三个入口分别为 `0x454750 / 0x454770 / 0x454730`，进入 `0x454120 / 0x454420 / 0x454020`。哈希种子与输入事件由驱动提供。
- **[逐位]** `fixtures/life_team_truth.jsonl` 在 3 段共 63 步后分别检查存活字节、死亡 tick 的有无和值、队伍字节、分队结果、实体键、完整等待桶和事件有效字段。包含 `u32::MAX`、实际 tick 0、漏帧、重复排队、未登记实体移除及 ID 重用。重连时两个订阅者和各自表的桶序由哈希决定，只比较载荷多重集并检查每个回调连续输出。Tick 逐项比较顺序与重复数。忽略填充字节及缺项的未初始化部分。另调 `0x3cbe80` 两次，比较 `"team":"Team1"` 和 `"team":"Team2"` 的原始字节。
- **[观测]** 读取 `0x3d3530` 入口处的锁字。24、25 在队伍锁内发布，27 的重连重播在生命锁内，`set_alive` 发布 27 前已经解锁。`0x4544fe` 释放生命锁后才清理整个等待表。
- **[观测]** `re/tools/evolutionator_oracle.py` 在 `0x51ec71 / 0x51edc7 / 0x51ef16 / 0x51ef41 / 0x51f1c9 / 0x51f352` 同时读取五个源互斥量。依次只有函数、位置、生命、生命、回合、队伍锁置位。两张生命表共用同一次持锁。`0x51f455` 五锁均空，返回后五份输入 Arc 强计数各减一。事件线程复制障碍掩膜，把 Arc 传到工作线程，后者复制各表。
- **[未知]** 自然线程调度下五次加锁之间是否恰有其他写入。这里也没有固定其他模块在同一 Tick 的处理顺序，或验证所有平台的连接快照。

```bash
.reference/venv/bin/python re/tools/life_team_oracle.py --check
.reference/venv/bin/python re/tools/evolutionator_oracle.py --check
cargo test --offline --test life_team_truth --test computer_player_truth --test evolutionator_truth
cargo test --offline --lib turn_captures_handles_and_worker_copies_current_state
cargo test --offline --features gdext-bindings --test wave4_slice3a_truth replay_life_events
```

## 19. 函数键盘、输入框与后端回调

在仓库根执行。原版运行需要本地 `.reference/game/Graphwar.pck`、Linux 动态库及 `.reference/godot/` 下的 Godot 4.7.2。先确保客户端已完成资源导入，原版日志器还需要本机套接字权限。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home"
export CARGO_TARGET_DIR="$CARGO_HOME/target"
P=.reference/venv/bin/python
"$P" re/tools/function_button_oracle.py --check
"$P" re/tools/function_input_oracle.py --check
cargo test --offline --lib key_property_reads_and_text_match_the_original
cargo test --offline --test graphwar_function_input --test plane_drawers_slice2_truth
cargo test --offline --test function_button_truth --test last_five
cargo test --offline --features gdext-bindings --test function_button_truth
cargo test --release --offline --features gdext-bindings --test function_button_truth
cargo build --offline --features gdext-bindings
cp "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so" client/libgw2_rebuild.so
"$P" re/tools/function_button_live.py
unshare --user --map-root-user --net sh -c 'ip link set lo up && python3 re/tools/scene_signals.py --check'
```

已有一键构建产物时，给上条命令中的 `--check` 加 `--client .gw2-build/client` 可对照玩家版。〔观测〕两种复原端均通过。`function_input_oracle.py` 还检查了 `0x4f43b5`、`0x4fdeea`、`0x4fe1d2` 和 `0x4f447a` 调用 `0x39fe10` 前传入的字符串地址、字节和长度。前三处均为 15 字节的 `force_update_cb`，最后一处为 20 字节的 `delete_char_at_caret`。

〔观测〕[场景信号检查](../tools/scene_signals.py) 在隔离回环内用 Godot 4.7.2 加载 Linux 2.0.60 原版和复原端。两者均将 `GraphwarFunctionInput.text_changed` 接到 `on_text_change`。直接插入 `x` 后文本和光标立即变化，至下一帧仍无信号。调用 `delete_char_at_caret` 当场收到空串，再对空框调用没有新信号。对屏幕按钮发 `pressed` 插入 `sin(` 同样没有信号。按一次 `⌫`，当下文本未变，到下一帧已依次收到 `sin`、`si`、`s`、空串。该检查也复算[启动快照](16-client.md#22-台账规模与复跑方法)并检查[广告容器信号](19-android.md#32-广告尺寸的读取和刷新)。

〔观测〕catabriga 在 2023-11-02 的 [Godot #84377](https://github.com/godotengine/godot/issues/84377) 报告了 4.1.2 的同一差异。Godot 4.7 的 [LineEdit 绑定](https://github.com/godotengine/godot/blob/5b4e0cb0fd279832bbdd69fed5354d4e5ad26f88/scene/gui/line_edit.cpp#L3204-L3206) 将退格接到 [`delete_char`](https://github.com/godotengine/godot/blob/5b4e0cb0fd279832bbdd69fed5354d4e5ad26f88/scene/gui/line_edit.cpp#L1971-L1986)，实际删除后调用 `_text_changed`。[插入方法](https://github.com/godotengine/godot/blob/5b4e0cb0fd279832bbdd69fed5354d4e5ad26f88/scene/gui/line_edit.cpp#L2281-L2305) 没有这一步。Linux 原版 `0x4f4320` 插入后单独延迟 `force_update_cb`，`0x4f4410` 则循环排入退格。〔推断〕前者可补上直接插入缺少的刷新。帖子没点名游戏，不能确认实现动机。

〔观测〕`re/tools/function_button_oracle.py` 执行固定哈希 Linux ELF 的 `ready` 片段，包括通道构造、两套管理器、真实 `pressed` / 长按循环和发送、接收函数。`fixtures/function_button_truth.jsonl` 包含三种树的路径与引用计数、1,299 组回调序列、单独的长按与回车链。在两次处理 `fire` 之间改变缓存文本，可区分调用时取值和延迟取值。Godot 类型、借用守卫与部分引擎方法由探针提供，客户端在 `0x516ad0` / `0x516510` 的入口截获。`force_update_cb` 在实际更新回调返回时截断，偏移标签的排版不在该探针内。

〔观测〕`re/tools/function_button_live.py` 检查原版库和 PCK 的哈希，用同一份 `re/tools/function_button_live.gd` 实例化两边主场景。禁用根节点的逐帧处理以隔离信号与延迟调用。原版 `PlayScreen` 有 58 颗 `GraphwarButton`，47 种非空普通键。1,238 组单键与连续键在触发当下和随后两帧分别比较文本、光标，另测回车后的焦点。这里只比较两端的引擎观测值。启用逐帧处理、真实服务端和绘制器的整端回归见 `client/tools/selftest.gd` 的 `play_screen` 组。

〔观测〕`re/tools/function_input_oracle.py` 复核注册跳板、重定位与引擎方法名字，从 `0x4fedc0` 执行到返回，记录 471 组输入的属性读取、插入内容、延迟刷新及事件接管顺序。类检查的结果、按键属性和引擎操作由探针提供。覆盖两张表的全部槽、三个直接比较、松开、重复事件、非按键和无效码位。见 [函数语言](03-function-language.md) §6.1。

〔观测〕双端脚本另外向聚焦的输入框派发 774 组物理按键，逐项比较当场及下一帧的文本与光标。包含可编辑和只读两种状态。随后打开根节点的输入派发，保持对局逐帧处理暂停，比较 32 组聚焦与失焦事件。含退格、方向键、空格和带非零 Unicode 的 Ctrl 事件。普通输入保留大小写。`client/tools/selftest.gd` 的屏幕按键检查使用同时回合，避免电脑先手直接淘汰本地士兵。另在顺序回合战役中检查单个准备圈、实际按键和回车开火。

### 19.1 对局退出期间的电脑线程

〔观测〕在复原端，电脑开始搜索后立刻断开并退出，曾在扩展卸载后出现段错误。调试器在卸载入口观察到工作线程仍在给候选函数打分。`compat/runtime/bot_workers.rs` 保存失去接收方的线程，在下一次代际预算检查时让它结束，并在卸载前等待其退出。正常回合仍由 `handle_tick` 收取结果并等待线程。〔未知〕原版在仍有工作线程时的卸载处理。此项仅作复原端宿主回归。已完成求解的原版宿主观察见 §509–510。

先按上节构建并复制动态库。在独立用户目录运行。准备阶段和开局重发的 `SoldierInfo` 都会触发 `pop.mp3`。探针在观察到电脑搜索后停止音效，等混音线程回收 0.2 秒，再确认仍是电脑回合且 `searching_bots > 0`，随即断开并退出。脚本末尾的标记早于动态库卸载，需同时检查标记、进程退出码与日志。〔观测〕先前在开局音效刚播放时强制退出偶见 `AudioStreamMP3` 残留。本项隔离了这一时机，没有验证该音频问题已解决。

`bash client/run.sh shots` 会把选定的 Godot 传给截图脚本。〔观测〕在 Xvfb + OpenGL、Dummy 音频下，连续 12 次执行截图流程有 7 次在退出时报告 `res://assets/sounds/pop.mp3` 残留。验收端在截图后断开连接、停音效并释放场景，再给混音器 0.2 秒，复跑 16 次，每次 17 张图均成功保存且未再报告残留。该等待只在 `--shots` 生效，不改变游戏或上述 AI 关停探针。截图写失败时返回 Godot 的错误码。截图含本地素材，保留在忽略目录。

```bash
set -e
GODOT="$PWD/.reference/godot/Godot_v4.7.2-stable_linux.x86_64"
export HOME="$(mktemp -d)"
export XDG_DATA_HOME="$HOME/.local/share" XDG_CONFIG_HOME="$HOME/.config" XDG_CACHE_HOME="$HOME/.cache"
mkdir -p "$XDG_DATA_HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME"
for i in $(seq 1 24); do
    log="$HOME/exit-$i.log"
    timeout -k 5 25 "$GODOT" --headless --verbose --path client \
        --script "$PWD/tools/bot_shutdown.gd" >"$log" 2>&1
    grep -Eq '^BOT_TURN .* searching=[1-9][0-9]*$' "$log"
    grep -q '^BOT_SHUTDOWN_READY' "$log"
    if grep -E 'ERROR:|panicked at|SIGSEGV' "$log"; then exit 1; fi
done
```

## 20. 客户端构造、事件队列与连接路由

`re/tools/game_client_oracle.py` 直接执行项目提供的 Linux 2.0.60 机器码。以下三份 JSONL 可独立重建。外部依赖与其余离线测试一致。

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
.reference/venv/bin/python re/tools/game_client_oracle.py --check
cargo test --offline --lib client_subscriptions_follow
cargo test --offline --test game_client_truth --test graphwar_game_client --test graphwar_local_player_manager --test server_connection_truth
cargo test --offline --features gdext-bindings --test server_gsm_slice3_truth --test wave4_slice3a_truth
.reference/godot/Godot_v4.7.2-stable_linux.x86_64 --headless --path client --script res://tools/join_handshake_probe.gd
```

- **观测**。`game_client_truth.jsonl` 先记录 `0x517690` 内 22 次容器插入。构造器和订阅函数均执行原指令。用 `0x3d38f0` 的实参、存储的虚表、回调环境里的弱引用和对应的管理器盒地址相互校验，按订阅编号还原原版 69 条注册顺序。四组散列种子的注册顺序相同。运行时同名回调按散列表遍历，注册次序不能用来断言投递顺序。复原侧装配见 [管理器台账](161-manager-gaps.md)。
- **逐位**。在给定时钟、配置与关卡返回值下，四组各执行 27 步，比较每步的队列输出、玩家列表、连接号、tick 和累计秒与纳秒。覆盖断点前后 1 ns、欠多帧、60 的倍数、u32 回绕、跨秒进位、重复连接与重复 id。`0x518400` 调用轨迹为每个到期步依次经过 `0x519450`、`0x518240`、`0x519840`、`0x3d3630`，末尾再探一次 `0x519450`。测试中的绝对时钟、哈希种子、配置和 `0x418170` 返回值均由探针指定。
- **逐位**。`client_request_truth.jsonl` 的 24 个上行事件各测四组，另有主动断开 1 帧。原版写入从 `0x459690` 经 `0x3d89e0`、`0x504500` 到写系统调用边界，分别限制每次最多写 1、3、19、65535 字节。复原侧使用同限制的内存流，比较含长度头的完整字节。原版两次 `0x4592d0` 合计只发一次断开帧并关流一次。
- **观测**。`connection_route_truth.jsonl` 执行服务端的两条订阅和派发。以六个有连接的 id 加一个不存在的 id，分别投递 5 和 10，模拟写成功与失败，共 28 组。记录传给 `0x3d89e0` 的流地址和失败时产生的 6。流表、写返回值与错误对象释放用探针控制。真实套接字上的回环测试只作回归。
- **未知**。这些结果不覆盖自然调度下每批 TCP 到达的时间与分段方式。握手探针在第 1、3、7 帧分别核对连接、状态、房名与四个非默认模式，避免把 `Setup` 当成已收齐全部帧。

## 21. 管理器的共享队列和回调次序

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
.reference/venv/bin/python re/tools/manager_sync_oracle.py --check
cargo test --offline --test manager_sync_truth
cargo test --offline --lib replay_the_fifteen_linux_callbacks
cargo test --offline --lib client_subscriptions_follow
```

〔观测〕`re/tools/manager_sync_oracle.py` 执行 `0x517690` 构造客户端。普通输入交给 `0x3e2830`，指定的本地 0、5 直接投至 `0x3d3530`。在 `0x3d3841` 记录刚出队的 72 B，覆盖内联入队路径，再用原版 `0x504500` 输出 JSON。`fixtures/manager_sync_truth.jsonl` 有四种散列种子，每种 62 步。第一步可看到构造时已经入队的 `GameStateInfo(Connecting)`。

〔逐位〕每组前 58 步直接对照构造事件、表更新、新连接重发和瞬时特效存量。覆盖 id 0 与 u32 最大值、重复目标、空串、中文、空段位、重复移除、重复特效 id 和寿命边界。整表重发按完整载荷和重复次数比较，保留皮肤、脸、帽子的相对次序。单元测试 `replay_the_fifteen_linux_callbacks_in_both_observed_orders` 再按每组原版 15 个移除回调的实际桶序重排测试实例中的回调值，对照全部 62 步，四组共 248 步。移除保留事件种类顺序，允许同一次遍历中士兵 id 的桶序不同。线上不重排。

〔观测〕原版末段在玩家 20 名下放一名存活和一名死亡的士兵。先运行 `0x477ae0`（状态管理器）时，`0x476a20` 查到所属士兵，给存活且有位置者添加 44。先运行 `0x455720`（士兵管理器）时，所属关系先被删掉，同样的父级 14 没有引出 44。两支都能观察到子级 14。所用种子 1、12345 先执行士兵回调，77、123 先执行状态回调。`0x476c8f` 从 `0x9c10c0` 分配特效 id，本轮在 69 条订阅后得到 70。该 id 与具体装配及进程内的分配历史有关。

## 22. 跨模块取号与靶子创建

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
.reference/venv/bin/python re/tools/id_maker_oracle.py --check
cargo test --offline --test id_maker_truth
cargo test --offline --features gdext-bindings --test server_gsm_slice3_truth --test wave4_slice3a_truth
```

〔逐位〕Linux `0x9c10c0` 和 Android `0x8b4378` 的初值都是 1。以 `0x9bac98 → 0x3c2530` 为阳性对照，Linux RIP 引用表命中下列十处。每处分别执行两平台原指令，输入 0、1、70、`0x7fffffff` 与 `0xffffffff`。返回寄存器保留旧值，内存按 u32 加一，最大值的下一号为 0。

| 取号位置〔观测〕 | Linux `lock xadd` | Android `ldxr` |
|---|---|---|
| 事件处理器订阅 | `0x3d4e15` | `0x4882d4` |
| 接入 TCP 连接 | `0x45b0f0` | `0x48c6d4` |
| 靶子 | `0x46f389` | `0x4a5770` |
| 开局同步的临时连接 | `0x46f6a6` | `0x4a5b64` |
| 轨迹终点爆炸 | `0x472930` | `0x4a89a4` |
| 命中实体时的特效 | `0x472d9f` | `0x4a8c68` |
| 玩家 | `0x473a54` | `0x4a991c` |
| 士兵 | `0x474b55` | `0x4aabc0` |
| 移除玩家时的死亡特效 | `0x476c8f` | `0x4acf78` |
| 后端订阅 | `0x514b59` | `0x406ebc` |

〔推断〕十处 Android 指令序列均为 `ldxr/add/stxr/cbnz`。实现选择 `Ordering::Relaxed`。指令能区分这里的读写与带获取或释放语义的指令，原源码写法仍未知。

〔观测〕`fixtures/id_maker_truth.jsonl` 由 Linux 客户端原构造器装配管理器。以自然计数 70 和注入计数 `0xfffffffe` 各跑 30 步，比较每步前后值和原版序列化的事件。`0x4739c0` 在非准备态或已有十位玩家时、`0x474a10` 在已有五名士兵时均不取号。`0x46f310` 接受两队，依次发 23、24（队伍）、51（`target`）、56（`SparkEffect`），生命由开局统一登记。`0x46f690` 开头的 5 与 6 共用一次分配。开局只比这两条。选色使用与原版探针相同的固定种子，颜色、队伍、靶子皮肤和特效类型都比完整字段。

〔未知〕上述执行不能给出真实多线程调度下的绝对 id。离线对拍用 `_scaffold::id_probe::IdProbe` 为测试线程指定初值，真实管理器不存编号游标。嵌入式服务端允许预加载，首个握手成功后把尚未绑定的玩家与机器人归给该连接。这是本仓库控制通道的兼容处理。

## 23. 房间状态、出手与结算

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
.reference/venv/bin/python re/tools/state_callbacks_oracle.py --check
.reference/venv/bin/python re/tools/room_cycle_oracle.py --check
cargo test --offline --test state_callbacks_truth --test room_cycle_truth
cargo test --offline --lib client_subscriptions_follow
cargo test --offline --features gdext-bindings --test server_gsm_slice3_truth --test wave4_slice3a_truth
```

### 23.1 角色、字段和订阅

〔观测〕两个脚本在 Linux 2.0.60 的 `0x517690` 构造 22 个管理器，使用原版队列、注册表、控制器与派发器。`0x477bc0` 另以两个角色分别构造，第 7 槽 296 B，数据 +208、+216、+224 依次为弱自引用、事件队列和容器弱引用。+284 为服务端角色，+288 为阶段。第 4、5 槽各 72 B，三项句柄从 +0 开始，映射从 +24 开始。第 4 槽按玩家号查连接号，第 5 槽按士兵号查玩家号。复原客户端按构造顺序登记全部 69 条订阅，见 §20–21。

〔逐位〕`fixtures/state_callbacks_truth.jsonl` 有 264 行。取值由原版对象和原版序列化输出产生。以下各类分开比较。

| 输入 | 行数 | 比对范围 |
|---|---:|---|
| 两种角色的构造 | 2 | 初始字段、空表和首条阶段通知 |
| 七种队列回调 | 232 | 两种角色及八阶段矩阵，另含人数、锁、消息、计时边界和断线案例。比对事件载荷与各标量、向量、计时器，新连接和皮肤级联对独立遍历按多重集比较 |
| 存活组合及回合上限 | 16 | 四种两队存活组合 × 未设置、0、6、u32 最大值。逐一切到八个阶段，检查胜方和待开火表 |
| 变更士兵数 | 10 | 合计 70 步。原版记录两条循环的调用次数，复原侧对照取号、事件及实际表变更。减员按双方各自的最后一个桶对应 id |
| 换图投票 | 4 | 每组由 11、11、12 依次投票。原版从 `0x3dee00` 处理 70，复原侧在 71 的回调入口给同一条消息。从下一条事件起比较，开局后的重发按多重集比较 |

〔观测〕`0x476320` 在准备态比较目标数与当前人数，分别调用 `0x474a10` 或 `0x476830`。加到 5 名后继续尝试不取号。减员时只有队列循环才修改士兵表。由 5 直接设到 2 时，三次都选中相同的末项，处理三条 14 后表中仍有 4 名。该现象针对直接调用，不能推成界面连按三次也必然如此。

〔观测〕连接 11 名下放玩家 171、士兵 172，连接 12 不持有玩家。只有两条连接都投票，普通房间才进入 `0x474490`。局名 `Level 2` 在 `0x473d00` 返回。单队或有待移除实体时，`0x474490` 在生成地形前返回。另将 175 设为对侧靶子，给 `getrandom` 返回递增字节 `00..1f`，原版依次进入 `0x466d20 → 0x466c20 → 0x4661a0 → 0x46f690 → 0x463da0`。两个闭包由 `0x957f80` 和 `0x957fa8` 的 +32 槽调用。比较生成的 13 个圆、两处坐标、临时连接的 5 与 6、生命、函数、首个回合和计时事件。

### 23.2 双人房间逐步对照

〔观测〕`re/tools/room_cycle_oracle.py` 将第 7 槽的角色设为服务端，给定时钟、位置、存活和回合。两条 5 进本地队列，两次玩家请求由 `0x3dee00` 处理。连接 11、12 对应玩家 70、73，各自本回合的士兵为 71、74。采集从准备完这些初值开始，上行请求走原版 `0x3dee00`，Tick 直接入队，每步清空 `0x3d3630` 的队列。`0x3d3841` 截取出队事件后用 `0x504500` 得到 JSON。没有套接字时序或画面证据。

〔逐位〕`fixtures/room_cycle_truth.jsonl` 共 18 条轨迹，244 次输入，474 个出队事件。12 条顺序回合分别覆盖左右朝向、直击、错高、挡墙、微分方程、错误表达式、空输入、超时和无坐标。3 种同时出手局面各采两种回合表桶序。Rust 每次按实际桶序选取对应原版轨迹，再逐步比较事件和字段。唯一独立归一化的是同一 tick 两条死亡 `LifeInfo` 的顺序。对撞点和未命中距离比 f64 原始位，对每条路径比点数与小端 x/y 原始字节的 FNV-1a 64 摘要，每步也比 600,000 字节主网格的摘要。摘要相同不能排除哈希碰撞。

〔观测〕`0x470eb0` 交给 `0x3c2bc0` 的配置含步长 0.01、独立复制的网格和共享的五个表。探针核对两个不同的分配和网格指针、网格全内容，以及位置、生命、回合、函数、队伍五个句柄。尾部四字节为 `[1, 函数模式, 1, 0]`。结果直接留在状态管理器 +48 的向量，元素长 32 B，包含未命中距离和被挡轨迹的射手号。同步时克隆连接号，重复确认同一连接不提前结算。执行入口 `0x472470` 安排开火、死亡、挖洞、特效和回合结束时刻。射手没有坐标时结果为空，跳过同步，下一 tick 结束回合。

〔观测〕`0x470840` 从 +232 精确取出触发键。`0x4708b6` 每项读 16 B，`0x47091f` 调用虚表 +32。已见虚表 `0x959350` 的回调大小为 0，目标 `0x4759f0`。进入结束阶段后以模块时钟加 300 记录返回准备室的时刻，事件时钟严格大于该值才切换。〔推断〕用装箱 `FnMut(&mut GraphwarGameStateManager)` 表达调用，原始类型别名未知。

## 24. 服务端装配与连接生命周期

`re/tools/server_connection_oracle.py` 从本地 Linux ELF 的 `0x4500c0` 执行到 `0x451a72`，随后通过 `0x3d3530` 和 `0x3d3630` 推动事件。底层监听、读写与关闭用内存流模拟，端口取 9876。哈希和随机源给定初值。原版保留了帧层、序列化、管理器、事件订阅与派发。探针不连接外部服务器。

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
.reference/venv/bin/python re/tools/server_connection_oracle.py --check
cargo test --offline --test server_connection_truth --test graphwar_ban_list_version
cargo test --offline --features gdext-bindings --test server_gsm_slice3_truth --test wave4_slice3a_truth
```

### 24.1 线程内的对象与订阅

〔观测〕`fixtures/server_connection_truth.jsonl` 前 20 行来自容器插入，下一行是房间订阅。回查 `get_module`、强弱引用计数、队列与容器指针，按订阅号核对回调环境及虚表 +32 的入口。20 个管理器共登记 79 项，房间信息再登记 9 项。独立进程的全局编号从 1 开始时，下一个为 89。内嵌客户端同进程时还会有其他取号。

| 对象 | 数据区内偏移 | 证据 |
|---|---|---|
| `GameServerData` 120 B | 名称 +0，队列 +24，事件处理器 +32，容器 +88，房间信息 +96，更新状态 +104，运行位 +112 | `0x451981..0x451a1a` |
| 房间回调环境 24 B | 容器 +0，更新状态 +8，房间信息 +16 | `0x4514bb`、`0x451560..0x451913`。`0x44e8f0` 读取五个管理器，`0x44ea90` 从第 3 槽的对象 +148 取端口 |
| 第 2 槽 `GraphwarBanList` 96 B | IP 集合 +0，连接号到 IP 的表 +48，桶宽分别为 17、24 B | Android `0x408460`、Linux `0x45b1a0`、`0x45af72` |
| 第 3 槽 `GraphwarServerConnectionHandler` 128 B | 自身弱引用 +0，连接表 +8，收包时间表 +56，队列 +104，容器弱引用 +112，监听流 +120，端口 +124，检查单连接的开关 +126 | `0x5229d0`、`0x45b020`。表项宽度 40 B、8 B，连接表保留完整套接字地址和流 |

〔观测〕`0x450810..0x450f29` 登记 43 项，分别是 Tick、37 项广播、两项定向、移除、封禁与清空。由 `0x45acd0` 等六处回调进入 `0x45b020`、`0x45a560`、`0x45aab0`、`0x45a7b0`、`0x45ad30` 与 `0x45a6b0`。转发包含已接入但未完成握手的流。`FunctionsCalculated`(38) 未在这张订阅表中。

### 24.2 帧、计时与连接归属

〔逐位〕其余九条轨迹共 103 步、288 个出队事件。按每步的流编号比较长度头和完整 JSON 字节、收件人和重复次数，另比关闭顺序、四张表、下一个编号和队列内容。新连接回调间的散列顺序可变，按回调分组比较，保留组内固定次序和连续性。表内同类项目按多重集核对。换队只放宽士兵间的次序。复原端各流上收到的广播序列还须与实际队列同序。

- 〔观测〕`equality`、`two_sockets_one_row`、`wrap` 覆盖拆开的长度头与负载、粘帧、单流、两流只有一条计时记录以及 32 位回绕。`0x45b579` 查连接表长度。`0x45b62e..0x45b632` 比较当前 tick 与最后收包 tick 加 600。第 3 tick 收齐两条请求，603 不超时，604 才移除。普通内嵌房走关闭单连接检查的分支。
- 〔观测〕`disconnect`、`send_error` 覆盖 EOF、超长、定向和广播写失败。一次失败的 TickReply 不排入移除。常规转发失败产生 6，再发送 6 仍失败时又产生一条 6。后续查表为空，流仅关闭一次。`0x3d87c9..0x3d87e2` 用两个重叠的立即数拼出 `Connection Lost`。
- 〔观测〕`address` 在 IPv4、IPv6 和同一 IP 不同端口间切换。断开清除映射，封禁仍在。新连接用被封 IP 请求加入得到 `You have been kicked.`。清空封禁后同址可加入。
- 〔观测〕`joining` 把服务端写给 8 号流的原始帧再喂给独立的 Linux 客户端 `0x3e2830`。它先记录玩家 `[91]`，第三个连接加入时收到重发的 `PlayerInfo`，本地编号成为 `[91,91]`，添加电脑后为 `[91,91,95]`。连接号不变。此处保留重复项。
- 〔逐位〕`palette` 覆盖十人加入和五次换队。比较 `0x464de8` 的 15 个 64 位选色起点与 `0x464f30..0x464f52` 额外抽取的 12 个 8 位颜色分量，及产生的每条色值。

〔推断〕IP 集合用 `HashSet<IpAddr>` 表达，与 `HashMap<IpAddr, ()>` 的区分缺少源码证据。泛型传输层、接受计数、用于对照的随机源及跨线程只读快照属适配。〔未知〕线程调度、真实网络延迟、未观测的系统调用失败，以及原版字段拼写。空连接的关卡命令会跳过，客户端建人后的时序见下节。

## 25. 战役开场与布局验收

`re/tools/campaign_open_oracle.py` 使用 §24 同一组 Linux 构造器、虚拟流和时钟。先向连接 89 依次提交握手和建人请求，随后按 `0x452400..0x452419` 的实参调用 `0x499740`。复算使用本机原版 ELF，不需要访问在线服务。

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
.reference/venv/bin/python re/tools/campaign_open_oracle.py --check
cargo test --offline --lib original_layout
cargo test --offline --test campaign_open_truth --test level_setup_anchors
cargo test --offline --features gdext-bindings --test wave4_slice3a_truth live_campaign
```

### 25.1 从建人到首回合

〔观测〕`fixtures/campaign_open_truth.jsonl` 记录 21 关、一次额外长重试和 6 次无操作。原版在 `0x3d3630` 入口记录已派发数和待发数，共 112 次。22 次开局已派发 324 个事件，返回前主队列另有 799 个事件。`starts` 记录 `0x466d20` 调用前和 `0x46f690` 入口的队列长度。此时第一次开局已有选色消耗，地形、实体位置、Bot 颜色和回合洗牌继续使用同一条随机流。`next_word` 在开局返回后由原版 `0x47f700` 再取一个 u64。

〔观测〕Rust 侧运行整个房间，比较提前发出的协议帧解码值、两个队列分界、剩余事件、首回合玩家与士兵、模式、生命、复原标志、下一个编号和下一个随机字。散列表以各自运行时的实序为准。测试先在空士兵表的克隆上预测队伍排列，选出队伍顺序匹配的房间，不改生产散列器。同队士兵和靶子按各表序号对应。`level_11`、`level_14` 先核实各自两条 `TurnInfo` 与回合表同序，才按玩家号比较相邻两条。JSON 解码比较不证明原始字节一致，零事件的中间派发仅由原版探针记录。

〔逐位〕在 `0x5041b0` 解码 `TurnLimitInfo`(57)，`null` 首字为 0，`0`、`6` 和 `4294967295` 首字均为 1，第二字为原值。未激活的第二字不比较。有上限时，开局队列里的 8 字节与状态管理器 +200 相同。`0x475a5e..0x475a7a` 检查有效位及回合数是否达到上限。

### 25.2 通过与被拒的布局

〔观测〕在每个 `0x46716a` 回调入口取当前障碍和最后一组 `PosInfo`，在 `0x468639` 取真实有向路径表，在 `0x46716e` 读返回值。38 张地形共 105 个完整布局，100 次调用路径函数。单元测试将每组坐标和障碍写回两个管理器，逐行比较可达列表的内容、顺序以及是否接受。`level_4` 默认流用 17 次，额外预取 27 个 u64 后用 61 次，后者在第 13 张地形首次通过。重试路径上的位置事件和丢弃边界见 [10-campaign.md](10-campaign.md) §5。

〔观测〕`fixtures/campaign_layout_truth.jsonl` 保存 26 组独立闭包调用。保留原版捕获环境，替换 `0x467530` 的返回表，以区分缺行、空行、不可达和方向。5 关额外换一次哈希初值。592 个案例比较布局结论、位置读取顺序、路径调用次数和查表顺序，直线探针按每项 x、y 的 f64 小端字节累计 FNV-1a 64，共 42,532 点。摘要不能排除碰撞。另向士兵表插入其他玩家的条目，观察打靶关按全表首项读取。独立案例不能说明这些布局会自然生成。

〔推断〕复原侧合并相同控制流的辅助类型与命名不计入原版函数。〔未知〕原版线程调度和编译前各闭包的变量名。连接失败或显式禁止建人的宿主提前退出等待，保留在适配层。

## 26. 战役打靶关从开局到结算

`re/tools/campaign_cycle_oracle.py` 从 §25 原版房间继续推进。各次依照真实连接协议发送更新函数、开火及同步确认，使用原版生成的坐标、障碍、队伍、回合限制和生命表。输入表达式只适用于固定随机流生成的这些布局。系统流由内存收发替代，时间直接推进到每个事件的前一 tick 和触发 tick，没有重放中间所有空帧。

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
.reference/venv/bin/python re/tools/campaign_cycle_oracle.py --check
cargo test --offline --test campaign_cycle_truth --test campaign_open_truth --test room_cycle_truth
```

〔观测〕`fixtures/campaign_cycle_truth.jsonl` 含全部 13 个打靶关的获胜轨迹，另有 `level_7` 和 `level_13` 的失败轨迹。15 局共 40 回合，409 次时间输入，1,109 个出队事件。去掉本地 Tick 和 40 条未广播的 `FunctionsCalculated`，套接字收到 660 帧。`tests/campaign_cycle_truth.rs` 对照两条序列和每一步内部状态，包含待发、同步名单、触发时刻、生命位和死亡 tick、回合计数、胜方字节、回到准备室的时刻。死亡和挖洞事件的 tick 由首批执行事件读出。两条 `level_13` 分别在第 5 回合部分命中和全清，胜方字节依次为 1、0。

〔逐位〕碰撞点和未命中距离比 f64 位，路径与主网格按 §23 的摘要校验，哈希不能排除碰撞。士兵保留实际编号，靶子按两侧初始桶顺序对应。只对结果向量中连续的未命中项按目标排序。网络内容比较解码值。额外的测试观察者由独立编号探针隔离。原版的函数入口和判定前后顺序见 [靶子与生命 §4](15-target-life.md)。

〔观测〕`checks` 来自 `0x475a77`（比较结果与两队存活位）、`0x475b83`（查活靶）、`0x475d2d`（写存活）、`0x475c14`（写胜方）、`0x475db5`（换回合）。记录到 16 次整组恢复，34 条 `LifeInfo{alive:true}`。在 `0x473591`、`0x473617`、`0x47364a` 核实生命周期内的借用，在 `0x475b8c`、`0x475c81`、`0x475d39` 核实临时借用已释放。〔未知〕这些操作对应原版客户端的实际显示延迟和音效，探针只运行服务端。

### 26.1 两份玩家补录的时间口径

〔观测〕历史提交 [3fda852 的第 34b 节](https://github.com/Cmd-GZ/graphwar2-rebuild/blob/3fda852/docs/06-verification.md#L4751) 留下两份补录的事件摘录。`1794176948` 的靶 233 从 tick 3889 死亡到 3990 恢复，相隔 101 tick，3992 记为等待函数。`1794177110` 的两次部分命中分别为 1414→1481 和 2512→2586，相隔 67、74 tick。第三发两靶均死，8479 进入终局。可用 `git show 3fda852:docs/06-verification.md` 回看摘录。这两份均不在冻结语料，本次只能从摘录复算间隔。〔未知〕客户端记录中的 2 tick 间隔由哪一环节引入。服务端原版探针里，复位和等待函数在同一次队列派发中。

## 27. 客户端建连与同步收包

```bash
.reference/venv/bin/python re/tools/client_connection_oracle.py --check
.reference/venv/bin/python re/tools/game_client_oracle.py --check
cargo test --offline --test client_connection_truth --test game_client_truth --test server_connection_truth
cargo test --offline --test server_gsm_slice3_truth embedded_game_server_and_client_connection_handler
```

〔观测〕从 Linux `0x517690` 构造完整客户端，保留 22 个管理器和 69 个订阅。`0x518320 → 0x45a340` 进入建连，在线程入口 `0x439e80` 取出原版栈上的 48 字节环境，另行执行 `0x438880`。捕获内容依次为 32 字节地址、流和连接状态的两个 Arc。`0x43aa80` 由测试调度器确认句柄已取走并返回成功。`0x516370 → 0x4592d0` 走真实断开逻辑。系统连接、非阻塞设置、套接字读写和关闭、日志输出与时间由测试提供，未连接公网。

〔观测〕`fixtures/client_connection_truth.jsonl` 的 12 组轨迹共 127 步，每组都在原版用两个散列种子运行。以每组第一遍为口径，`0x45a0e1` 共记录 103 个返回值，含 6 个 None 和 52 个 Err（含 WouldBlock）。`0x3e2830` 分发 53 次，其中 8 次为本地合成的断线事件。每次核对流锁为 1、连接对象由回调独占、队列与模块弱引用地址分别指向对象 +56 和 +64。`0x3d3841` 记录 181 个出队事件。双向状态、函数表大小、当前 tick、已用时间和未消费字节数逐步对照。

〔逐位〕每组第一遍合计写出 2,185 字节，含大端帧头。两次运行有 12 步呈现不同的订阅者次序。测试只接受同一遍的出队顺序和对应写出字节，既不单独重排出队结果，也不混用两遍的网络帧。读入的报文按解码字段比对。每次完整帧在 `0x3d8914` 采集反序列化返回的 72 字节，核实其原样传到 `0x45a0e1`。

〔观测〕`fragment` 覆盖单字节头、只有帧头、缺最后一个字节和争锁失败。`invalid` 依次输入坏 JSON、非法 UTF-8、空正文与超长前缀。`failure-retry` 和 `reuse` 区分连接失败与重新连接。`function-retention` 在多次 Setup 之间发送两名持有者的函数，客户端函数表大小依次保留为 1 和 2。各分支后果见 [客户端连接状态机](09-network.md#31-graphwarclientconnectionhandler)。

〔推断〕复原端用泛型替换 TCP 以注入同样的输入，界面统计只记录事件名和近期函数摘要。回放重置和取消宿主工作线程的行为不由这组样本裁决。〔未知〕真实操作系统调度竞态、客户端和另一个进程之间的网络延迟分布，以及未覆盖的散列种子下所有回调的相对次序。

## 28. 收包舍入与客户端点列

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$CARGO_HOME/target
.reference/venv/bin/python re/tools/event_codec_oracle.py --check
.reference/venv/bin/python re/tools/client_function_oracle.py --check
.reference/venv/bin/python re/tools/replay_function_oracle.py --check
cargo test --offline --test graphwar_event
GW2_ORACLE_PYTHON="$PWD/.reference/venv/bin/python" cargo test --release --offline --test client_connection_truth --test replay_function_truth -- --nocapture
```

〔逐位〕对相同的 JSON，分别检验发送字节和原版解码后重编码的字节。前者直接传入距离十进制原文最近的双精度值。后者将原始字节交给 Linux `0x5041b0 → 0x504500`。`fixtures/event_codec_truth.jsonl` 保存输入、输出摘要与每处替换，测试按字节偏移倒序应用修改，逐帧核对完整输出。三组输入合计 52,499 种不同的切片，相同切片复用原版执行结果。

| 输入 | 事件数 | 重编码后变化 | 变化范围 |
|---|---:|---:|---|
| 官服帧 | 1,717 | 24 | 26 个字段，涉及 AddObstacle 10 帧、PosInfo 7 帧、EffectInfo 3 帧、FunctionPoints 2 帧、QueueDestroyObstacle 与 DestroyObstacle 各 1 帧 |
| 回放摘录 | 4,646 | 15 | FunctionPoints |
| 冻结的 401 份回放 | 103,183 | 101 | 分布在 80 份文件中，均为 FunctionPoints.end_x |

〔观测〕回放摘录和全量回放有重合。复原端用 `serde_json` 的默认浮点读取路径处理报文。测试依赖的 `arbitrary_precision` 只用于保存夹具数值原文，不能让 `from_value` 代替实际收包调用。原件中的 serde 与 serde_json 版本见 §409，完整特性组合仍〔未知〕。

〔逐位〕`fixtures/client_function_truth.jsonl` 从原版离线连接送入 76 个完整帧，按 36 步观察 105 次队列出队、26 次点列写入与 257 组可见时间查询。沿 `0x3e2830 → 0x3c2530 → 0x3cae50 → 0x456810` 和队列泵 `0x3d3630` 保留实际函数执行。开启 `GW2_ORACLE_PYTHON` 后从原版另取 14,962 对坐标，逐字节核对。普通模式 Team1 从 `(-1,0)` 到 `end_x=1`，修正式 `0`，得 214 点，末点横坐标 `0.9968750000000041`。只把起点纵坐标改为 0.5 就只保留起点。终点改为 `-0.9906250000000001` 或 `-0.9906250000000002` 分别得到 2 点和 1 点。

〔观测〕缺队伍时已有点列保持原状，区间反向则能写入 `Some([])`。同批的 `FunctionInfo` 早于士兵归属信息到达时，队列回调仍可把历史记在玩家 20 下。同批移除实体并发送点列时，移除队伍的回调尚未执行，当前批仍可写入，新一批才会因缺队伍跳过。

〔逐位〕`fixtures/replay_function_truth.jsonl` 记录每条路径所用的队伍、模式、函数与点列报文在回放中的下标（从 0 开始），另记点数、CRC32 与可选的对照点数。`re/tools/replay_function_oracle.py` 在 x86-64 CPU 上加载指纹匹配的原版库，用 `0x517690` 构造离线客户端，经 `0x46bb90` 取槽 8，读取步幅为 120 的记录。在普通模式 741 条与微分方程 550 条路径上，直接核对 8,069,269 对坐标共 129,108,304 字节。未设置 `GW2_ORACLE_PYTHON` 时仅检验长度与摘要。

〔逐位〕对 101 条端点值变化的路径，在原版内只把解码后事件 `+24` 的 `end_x` 换为距 JSON 原文最近的双精度值再执行一次。正常解码比对照少一个点的有 Team1 14 条和 Team2 3 条，另 84 条长度不变。两组的共同前缀均逐字节相同。这项实验只重放每条曲线的输入，未播放整局，也未用客户端末点反推服务端命中。

〔观测〕脚本另直调 `0x3c2530`，从 `(-25,0)` 向右画 `0`，无裁剪和碰撞。步长参数 `0.01` 返回 5,334 点，首个单位区间 107 点，末点横坐标 `24.9968749999951`。参数 `0.5` 返回 101 点，首个单位区间 3 点，末点横坐标 `24.90234375`。两者均包含起点。

演示装配的回合和历史探针仍单列。槽位连通、测试条数和以上路径数均不追加到 527 个可归属函数的分子。三轴独立复跑时，`fire/default` 与 `batch/default` 死亡集合分别为 366/385 和 366/385，`batch_conv/batch/strict` 为 347/385。各轴内容 647/1,080、种类 1,075/1,080、挖洞点 207/294，均与原基线一致。

## 29. 事件类型与内存布局

```bash
.reference/venv/bin/python re/tools/event_layout_oracle.py --check
cargo test --offline --test event_layout_truth --test graphwar_event --test wire_format
.reference/venv/bin/python re/tools/test_event_accounting.py
for mode in tsv tsv2 tsv4; do
    .reference/venv/bin/python re/tools/struct_audit.py "$mode" --check
done
```

〔逐位〕Linux x86-64 的 `0x5041b0 → 0x504500` 与 Android arm64 的 `0x4691a4 → 0x46947c` 各解码一次，成功时再序列化。取两组帧摘录中的 58 种事件字段，另补 16 种，全部换成可定位的样本值。74 个基准输入加 1,380 个变体，两端各接受 616 个、拒绝 838 个，成功输出逐字节一致。原版输出保存在 [event_layout_truth.jsonl](../fixtures/event_layout_truth.jsonl)，`checks` 中 `true` 表示原样输出，字符串表示改写后的完整输出，`null` 表示失败。接受的容器形态、可选字段和整数边界见[协议的解码范围](07-protocol.md#12-解码器接受的范围)。

〔逐位〕另送入空字节、未知事件和非法 UTF-8 三例。两端时间固定为 2025-01-01 零时 UTC，截取 fd 1，逐字节核对全部 841 次失败输出，包括行号、原文或十进制字节数组、句点和换行。有效 UTF-8 解码事件失败打印 `src/graphwar_event.rs:1149`，无效 UTF-8 打印 `:1154`。复原端子进程检查这三例打印的正文和输出流，跳过实时时间戳。

〔观测〕两种架构均写入 72 字节返回区，前后各 8 字节保护区保持原值。嵌套字段展开后，两端 124 个位置与复原端按借用字段地址计算的偏移均吻合。`FunctionInfo` 的原式在 +8、修正式在 +32、所有者在 +56。`EffectInfo` 的坐标在 +8 和 +16，编号在 +24，开始时钟在 +28，效果种类在 +32。`RankInfo` 的可选排名在 +8，实体编号在 +16。

〔观测〕73 种原版事件首字为最高位与编号的按位或，另一个 `GameInfo` 的样本首字为 17，与房名容量相同。Linux 和 Android 失败首字为最高位与 74 的按位或。其他平台与空值差异见[§111](#111-各端事件解码与空值)。复原测试核对编号映射、房名容量、类型大小及字段偏移，未把编译器填充、堆地址或隐藏的判别编码作跨版本承诺。〔推断〕`SocketAddr` 等源码类型的选择符合上述接受域、重编码和布局，原作者的类型别名仍未知。

〔观测〕Android 固有方法 `0x4691a4`、`0x4693c0`、`0x46947c` 与 serde 实现 `0x4695ac`、`0x469c54` 按所在 `impl` 区分。字段数、架构数和用例数均不计入原版函数分子。三轴按本篇回放命令复跑，`fire/default` 与 `batch/default` 的死亡集合各为 366/385，`batch_conv/batch/strict` 为 347/385。三轴各自内容 647/1,080、种类 1,075/1,080、挖洞点 207/294。

## 30. 回放录制与读取

### 30.1 从订阅到落盘

〔观测〕Linux 的订阅闭包包含记录逻辑。macOS 2.0.60 的同名闭包通过弱引用调用独立的 [`save_event` 方法](#136-macos-的事件记录掩膜快照和字符截取)，复原端按这个方法边界接线。

〔观测〕本地与远程客户端分别在 Linux `0x51564c` 和 `0x515a03` 调用 `0x3d5260`，随后 `0x515658` / `0x515a0f` 调用 `0x469c70`，最后才到 `connect`。用原版 `0x517690` 构造客户端，再执行 `0x515611..0x515660`，22 个模块 69 条订阅变为 23 个模块 101 条订阅。两条路径共同的第 23 个模块是 `GraphwarGameRecorder`。回放客户端沿用 22 个模块。去掉探针自身的事件计数，Linux 与 arm64 `0x3d7e3c` 新登记的 32 个名字次序相同，前五个依次是玩家、实体移除、士兵、目标、队伍。arm64 仅截取订阅调用，Linux 继续执行真实订阅、派发与保存。

〔观测〕Linux `0x3d4fa0` 在弱引用失效时返回。缺少时钟、时钟已被可变借用、录制器本身已被借用，分别进入 `graphwar_game_recorder.rs:107:105`、`:108:41` 和 `weak_caller.rs:17:28`。`0x3d5044` 克隆事件，`0x3d508b` 写入派发当时槽 1 时钟的 `u32`。内存记录 `EventInfo` 从 `+0` 放 72 字节事件，从 `+72` 放 tick，步幅 80。录制器本体 56 字节，依次为事件向量、自身弱引用、队列、容器弱引用和上次状态。〔推断〕末字段按 `Option<GameState>` 表达，构造值 8 及对 6、1 的比较已见，原声明未见。

〔观测〕先追加，后换状态。进入 `EndingGame` 时，若上一状态不是 `EndingGame` 则自动保存。重复的结束事件只追加。从结束转入 `Setup` 时把本条也清空。`0x3a70a1` 和 `0x3b3f96` 两条根节点路径另行保存，空向量也写出 20 字节的 gzip。脚本在模式和客户端存在性检查之后分别从 `0x3a7077` 和 `0x3b3f64` 进入，继续执行 `0x5164b0` 取录制器和 `0x3d5740` 保存。〔推断〕把外围 `mode - 1 < 2` 解释为战役和多人模式，未穷举原版整个根节点输入。

〔逐位〕`0x3d59bf`、`0x3d59e6` 先写 `event`、后写 `tick`，每条结尾都有 LF。`0x3d5c1d` 与 `0x3d5c3d` 取压缩等级 6。喂给写入器整段 UTF-8 后核对交给 Godot 的 gzip。`fixtures/game_recorder_truth.jsonl` 共 55 行，包括 5 次成功写入的 1,141 字节与 2 次打开失败。〔观测〕目录为 `user://replays/`，文件名取 Unix 秒数，写模式 2。成功路径在 `close` 后清空向量（`0x3d5e3a`），打开失败也清空（`0x3d5b3f`）。此处替换了系统时钟、Godot 文件和数组接口。离线 Rust 测试注入存储端，不会触碰用户目录。

清空时的状态、文件关闭时点、异常路径和两端玩家库读写对照见[§298](#298-录制器的状态和保存顺序)。

### 30.2 从文件读回事件

〔观测〕`0x3d76f0` 更新 24 字节的文件名向量，保留宿主顺序、重名和空名。列表更新使用控制器 `+16` 的常驻读取器（`0x4c6e59`），点击播放使用栈上新读取器（`0x4c69ce..0x4c69ef`）。加载文件的入口是 `0x3d7950`。目录前缀由 `0x3d79af`、`0x3d79bd` 的重叠立即数写入。`0x3d7a3d` 读模式 1，`0x3d7a89` 设置上限 10,000,000 字节，`0x3d7a8e` 调用读取。文件与解码器的清理顺序见 [§254](#254-读取回放时的名字文件与解压器)。〔推断〕根据 `0x3d83ae` 释放文件名时读取的容量和前面使用的指针与长度，参数取按值 `String`。

〔观测〕`fixtures/replay_reader_truth.jsonl` 的 422 行包括 4 轮目录刷新、17 组边界和 401 份冻结回放。首个 gzip 成员 CRC 错误、截断、非 UTF-8、无法打开或直接给明文均得空表。串接第二个成员或附尾字节不影响首个成员。有效 UTF-8 内，局部坏行只跳本行，保留其后的合法行、重复与倒退的 tick。载荷接受全部 74 个事件变体，录制器仅订阅其中 32 种。分析工具额外接受的纯文本输入不进入正式读取入口。

〔逐位〕分两次比较同一批文件。第一遍只解压再压缩，10,608,266 字节明文还原出 1,025,984 字节，401 个文件逐份等于原文件。第二遍走原版 `0x3d7950`，直接把读出的向量交给 `0x3d5740` 重写。103,183 条事件全部保留，321 个文件等于输入。其余 80 个文件合计改写 101 行，对应 §28 的 `FunctionPoints.end_x`。设置 `GW2_ORACLE_PYTHON` 后，Rust 输出与原版第二遍生成的 1,025,938 字节逐字节相同。未设置时只比对大小、CRC、行数、改写数量与是否等于原文件。

〔观测〕另用复原端 Godot 在临时用户目录运行第 7 关自动保存和第 0 关中途退出保存，回读两份文件，确认播放不再生成新录像。局面和记录长度随运行变化。这是客户端集成检查，原版证据来自上述 ELF 和冻结语料。399 份非空原始文件中，285 份从 tick 1 的 `Connecting` 开始，217 份以 `EndingGame` 结束。〔未知〕两份空回放与其余文件的实际保存调用栈。

### 30.3 复跑

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
.reference/venv/bin/python re/tools/game_recorder_oracle.py --check
.reference/venv/bin/python re/tools/replay_reader_oracle.py --check
GW2_ORACLE_PYTHON=$PWD/.reference/venv/bin/python cargo test --release --offline --test game_recorder_truth --test replay_reader_truth -- --nocapture
cargo build --offline --features gdext-bindings
cp "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so" client/libgw2_rebuild.so
python3 re/tools/live_replay_check.py
R=.reference/replays/gw2-replays-snapshot/replays
cargo run --release --offline -q --example replay_attrib -- --dir "$R" --drive fire --policy default --json f.jsonl
cargo run --release --offline -q --example replay_attrib -- --dir "$R" --drive batch --policy default --json b.jsonl
cargo run --release --offline -q --example batch_conv -- --dir "$R" --policy strict --drive batch
```

〔观测〕三轴各自内容 647/1,080、种类序列 1,075/1,080、挖洞点 207/294。死亡集合 `fire/default` 为 366/385，`batch/default` 为 366/385，`batch_conv/batch/strict` 为 347/385。保留 433 批内容差异。回放文件对拍与结构核验均不增加函数分子。

## 31. 回放播放与检查点

### 31.1 从读取器到后端

〔观测〕Linux `0x514f20` 取后端 `+0x1d0` 的玩家配置，为 `[::1]:0` 构建离线客户端（`0x517690`）。`0x514f9a` 用读取器的事件向量构建播放器，`0x514fb8` 先安装客户端（`+0x1e0`），`0x514fe8` 处理旧播放器，`0x51503c` 重新订阅，`0x515052` 调用“下一检查点”。新播放器的 tick 是 0，首项为 0 时会跳过该项。未插入额外的 `Setup` 事件。

〔观测〕播放器从后端 `+0` 开始，占 96 字节。`+16` 直接接管 `Vec<EventInfo>`，`+40` 与 `+64` 各有一张 `Vec<u32>`，`+88` 为 tick。Linux `0x3d7086` 写首字为 0，构造后 `+8` 保留预填值。`0x3d62c5` 和 `0x3d62d4` 在派发前写 1 和事件下标。外层 `0x515de3` 以 2 判定播放器缺席。〔推断〕内层游标采用 `Option<usize>`，外层采用 `Option<GraphwarReplayPlayer>`，尺寸和字段偏移有编译期断言。原始类型拼写未知。当前后端与活体客户端共用一份播放器，后端其余字段仍未全部按地址对齐。

〔逐位〕401 份文件经原版 `0x3d7950` 产生 103,183 条事件。Linux `0x3d6d70` 接收完整向量，Android 2.0.60 `0x3d9878` 接收每条的事件种类、相关状态或特效字段及 tick。两个构造器输出的 2,754 个普通检查点与 1,591 个剪辑检查点逐项相同，复原端从文件独立读取再作相同的对照。Android 投影不搬运指针，未对照 Android 端的解压与文本解码。

- 普通表取 `ExecutingResults` 的事件 tick，以及 `ExplosionEffect.start_tick` 按 u32 加 9 的结果。剪辑表取 `WaitingForFunctions` 的事件 tick。
- 非空文件将**最后一条**的 tick 加入两张表，然后各自排序去重。事件向量保持文件顺序。空文件两表皆空。
- Linux 后端 `0x515140` 与 Android `0x40745c` 均查找严格大于传入值的下一剪辑点。对各文件取 0、u32 最大值和每项前后各一拍及本拍，去重后 5,568 次查询的有无与值全部相符。样本 `1782763999` 在 14 查询得到 79，在 79 查询得到空。

### 31.2 一帧内的顺序

〔观测〕`re/tools/replay_player_oracle.py` 从 Linux 原函数进入，给出单调时钟、线程局部存储和配置。后端有真实的客户端、22 个模块、69 条订阅，界面订阅表为空。没有挂接本地服务端、LAN、Broker 和场景。按钮入口在完成匹配后切入，在声画更新前退出。11 组受控输入加 `1782763999`、`1793897298`、`1783255495` 三份原文件，共 14 段、153 步。

1. `0x515dc0` 先在 `0x515df0` 调播放器 `0x3d7380`。只读一次时钟计数，按文件顺序经 `0x3e2830` 直接派发连续的 `tick <= 采样值` 事件。遇到首条未来事件就停。状态能立刻改变，同时产生的队列项可留到后续帧。即使已到 EOF 也会把采样值写回播放器。
2. `0x515df8` 经槽 `0x9bc468` 调客户端 `0x518400`。`0x519450` 判定距离上一次进度严格超过 16,666,666 ns 才执行 `0x518240` 和 `0x3d3630`，随后重新判断。每步处理队列，帧内不重新运行播放器。`equal` 在恰好一个周期时没有推进，再过 1 ns 进一拍。
3. `catchup` 在 tick 3 恢复，300 ms 后一帧补 18 拍到 21。该帧播放器仍是 3。墙钟不动再跑一帧，才派发 tick 4 和 7 的两条事件，队列积压 2 项。已去掉曾经每帧最多 12 步和超限重设时基的逻辑。
4. `0x3d7270`、`0x3d6080`、`0x3d7630` 分别暂停、切换、查询。冻结时刻纳秒字段为 `1_000_000_000` 表示没有冻结时刻。暂停时已经到期的步骤仍能执行。

〔观测〕轨迹共 68 帧、217 次到期判断、66 次区间注入、1,317 次直接派发、2,996 次注入内联位置的单步、2,272 次独立入口的单步和 6,484 次队列处理。测试分别走后端与独立客户端入口，对照每次派发的下标、种类和两个计数器，以及每步游标、时基、累计时长、冻结时刻、客户端步数、状态、[待发士兵名单](#77-轨迹裁剪与计算确认)、两级队列长度、名称与效果数量。原函数各调用点的计数用于解释轨迹。未逐字段比对所有管理器内部状态或画面。

### 31.3 跳转和逐帧播放的区别

〔观测〕`0x3d61a0` 只派发严格早于目标的连续事件，每条先派发再处理队列。处理后状态小于 2 时直接写时钟计数，否则逐拍处理队列追到事件 tick。最后逐拍处理队列追到目标，再同步时基，即使此前没有消费任何事件。三个检查点入口都以冻结时钟结束。〔推断〕两处推进都调用客户端 `tick`，前一处被内联。依据见[§272](#272-回放跳转时的时钟和状态)。

| 操作 | Linux 入口 | 目标与起点 |
|---|---|---|
| 下一处 | `0x3d68b0` | 首个严格大于播放器 tick 的项，从游标下一条开始。无目标也会暂停 |
| 首处 | `0x3d6a40` | 首项或 0，先将计数写成目标，从文件头注入 |
| 上一处 | `0x3d6bb0` | 首个大于等于当前 tick 的下标饱和减一。非空表先把计数写成**首项**，从文件头注入 |
| 单步 | `0x3a6a06` | 从游标下一条开始，目标为播放器 tick 按 u32 加一，保持原来的暂停状态 |

〔观测〕回到前面不重建管理器。`retain` 在 tick 2 加入实体 59 的名字，从 3 退到 1 后名字仍在。`zero` 从 4 退到 0 时未消费事件，游标仍是 3，仍有 1 项待处理。画面清理另有路径。`re/scaffold/replay.rs` 保留分析用快照、浮点时间推进与 C 接口，手动按绝对 tick 重建快照不属于原版的检查点按钮。

### 31.4 复跑

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
.reference/venv/bin/python re/tools/replay_player_oracle.py --check
cargo test --offline --lib player_truth -- --nocapture
cargo test --offline --test replay_player_truth -- --nocapture
```

〔观测〕使用 §30.3 的三条命令分别复跑，各轴内容 647/1,080、种类序列 1,075/1,080、挖洞点 207/294。死亡集合 `fire/default` 为 366/385，`batch/default` 为 366/385，`batch_conv/batch/strict` 为 347/385。433 批内容差异保留。播放轨迹不用于抬升函数覆盖分子。

## 32. 回放列表与点击回读

### 32.1 控制器与条目

〔观测〕Linux 根节点 `0x3a4046` 调 `0x4c6b40`，对应 Android 2.0.60 `0x4cadfc`。Linux 建通道后在 `0x4c6c50` 调 `Rc::new_cyclic_in` 单态化实例 `0x523410`。后者分配 184 字节，按 `ReplaysContainer` 查找容器。返回时强计数 1、弱计数 2（包括隐含弱引用）、借用计数 0。接收端随控制器一起返回。根节点用 `+0xa0` 存接收端、`+0x16e8` 存控制器句柄。

| 控制器偏移 | 观测到的内容 | 读写位置 |
|---|---|---|
| 0 | 发送端，16 字节 | `0x5235d3`、`0x4c7bb4` |
| 16 | 读取器的文件名向量 | `0x5235c0`、`0x4c6e59`、`0x4c70f2` |
| 40 | 待处理文件名双端队列 | `0x4c6e5e`、`0x4c6f51` |
| 72 | 指回自身分配的弱引用 | `0x5235eb` |
| 80 | 文件名到行节点的哈希表，桶步长 40 字节 | `0x4c6d0e`、`0x4c7d71` |
| 128、144 | 根节点和列表容器，各占 16 字节 | `0x523617..0x52362c` |

〔观测〕正式构建中控制器占 160 字节，按上表存储节点。离线宿主以两个字标识节点。Godot 调试构建可带附加类型检查字段。生产控制器直接持有节点，当时调试目录、路径报告及 Godot 调用位于 `re/scaffold/replay_screen.rs`。Wave N 后的 [Godot 宿主](../../src/graphwar_replay_control.rs) 位于 `godot_host`。`ReplayEntryInfo` 在 `0x4c7023..0x4c7083` 从栈 `+0x90` 起初始化，三个字符串依次为文件名、UTC 时间和对局名，条目 `+72` 为可选回合上限，`+80..+83` 依次为函数、回合、坐标和时间模式。只对照可识别字段，未比较空选项的无效载荷或填充字节。

〔观测〕`fixtures/struct_audit2.tsv` 的历史键 `ReplayControl` 保留原扫描口径的 `unknown`。该行按 `0x4c6f40` 内的 `r14` 聚合偏移。`0x4c6fd8` 先保存第二实参，`0x4c7cf3` 取回至 `r14`，`0x4c7fd6`、`0x4c8197`、`0x4c8359` 和 `0x4c85db` 依次读四张纹理表。这个窗口不能用来判断控制器的尺寸。上表来自 `0x523427` 的分配、字段写入和原版构造结果。`0x523410` 仍按标准库单态化登记。

### 32.2 文件如何变成行

〔观测〕`re/tools/replay_control_oracle.py` 执行 Linux 构造、刷新 `0x4c6cc0`、处理 `0x4c6f40` 和按钮回调。宿主提供 Godot 目录、文件、节点、文本和带编号的纹理句柄。gzip、事件反序列化、时间格式化、哈希查找、按钮订阅向量和消息通道走原函数。脚本从原版写入的回调环境与虚表 `0x95f150 + 32` 核对入口 `0x4c69a0`。纹理编号验证选择了哪个模式，未比对图片像素。

- 刷新先释放全部行再清表。读取器保留目录顺序，待处理队列清空后逆序填入。每帧弹出一项，空名和重复项也各占一帧。原版先读文件，再按对局名为空、文件名已存在的顺序检查。
- 依文件顺序取 29、45、46、47、48、57 六类事件最后一次出现的值。`0x4c84f3` 和 `0x4c8713` 两次查找 `TimeModeButton`。第一次仅在文字为空时设时间图标。第二次如有限额，先清图标再写十进制文字。0 和 4,294,967,295 都能显示。
- 28 个受控目录项得到 22 行、2 个重复文件名和 4 个空对局名。另把 401 份冻结文件分 11 组运行，逐帧得到 390 行、11 个空名、21 行限额。限额 1、5、6、10 分别出现 1、8、7、5 次。11 个空名含两份空记录，另九份合计 66 条事件，无 `GameNameInfo`。分组用于限制模拟堆占用，Godot 端另跑整目录。

### 32.3 同帧点击与根节点

〔观测〕点击时 `0x4c69ce` 对栈上新读取器列目录，`0x4c69ef` 用捕获的文件名重新打开，`0x4c6a01` 发送。原版的 40 字节捕获区含发送端和文件名。玩家版的实际按钮也直接保存这两个字段（§211）。开发版另带目录覆盖和路径报告。原件改写两次又移走，三次点击得到长度 2、1、0 的向量。文件名已不在目录里也尝试打开。读取器原有目录保持不变。

〔观测〕从 `0x3a6a23` 执行到 `0x3a6b18`。`0x3a6dd8` 接收后每次都在 `0x3a6e3d` 通过槽 `0x9ba948` 调 `0x514f20`。逐次核对送入后端的向量与发送时的容量、指针和长度相同。三次启动后才运行 `0x3a6a4e → 0x515dc0` 和 `0x3a6b0b → 0x4c6f40`。最后的空回放也替换播放器。原版探针未挂接对局屏、服务端、LAN 或 Broker。对局屏存在时另有 `0x3a6e69` 和 `0x3a6aaf` 调用，未据此断言声画同步。

〔观测〕复原端 Godot 在临时用户目录中另做集成检查。整目录每帧消耗一个文件，逐行对照顺序、日期、对局名、限额文字与图标有无。用单独的临时文件验证改写、移走和同帧连点。调试用 `live_start_replay_path` 与 `live_start_replay_text` 仍会拒绝空输入，实际行按钮走事件通道。

### 32.4 复跑

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
.reference/venv/bin/python re/tools/replay_control_oracle.py --check
cargo test --offline --test graphwar_replay_control --test lobby_replay_control_truth -- --nocapture
cargo test --release --offline --features gdext-bindings --test graphwar_replay_control --test lobby_replay_control_truth -- --nocapture
cargo build --offline --features gdext-bindings
cp "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so" client/libgw2_rebuild.so
python3 re/tools/live_replay_check.py
```

〔观测〕§30.3 三轴原命令复跑。各轴内容 647/1,080、种类序列 1,075/1,080、挖洞点 207/294。死亡集合 `fire/default` 为 366/385，`batch/default` 为 366/385，`batch_conv/batch/strict` 为 347/385，保留 433 批内容差异。

## 33. 后端订阅与客户端替换

### 33.1 同名事件的两层编号

〔观测〕Linux `0x515b30` 收下玩家配置。`+0xe0` 为空的输入文本，`+0xf8` 是 `Graphwar Game`，`+0x1d0` 和 `+0x1d8` 分别是玩家配置与订阅表的 Rc。客户端槽 `+0x1e0` 及 Broker 槽 `+0x228` 为空。客户端占 72 字节，末尾的模块容器 Rc 位于后端 `+0x220`。自动重订阅只依赖客户槽首字和后端订阅表。

| Linux 入口 | 观测到的动作 |
|---|---|
| `0x514b40` | 先取 `0x9c10c0` 的旧值作为登记编号。复制事件名，在可变借用中写入 48 字节桶，释放借用再注册转发器。无客户端时保留登记。 |
| `0x514d80` | 共享借用整张表，遍历当前所有登记。对同一客户端重复调用会追加转发器。 |
| `0x515320` | 客户端为空就释放克隆的 Rc。否则分配 16 字节环境，保存表的 Rc 和登记编号，尾调客户端 `+8` 的 `0x3d38f0`。 |
| `0x3d38f0` | 根据事件名选桶。`0x3d4e15` 用同一计数器另取一个编号。未知名字在 `0x3d46ad` 触发 `explicit panic`，未走到第二次取号。 |
| `0x5153f0` | 虚表 `0x961fa8 + 32`。独占借用登记表，按编号查找，命中时经回调虚表 `+32` 转交事件。缺项直接返回，调用期间借用标记保持 −1。 |
| `0x5147f0` | 先调用 `0x516370` 断开，再丢弃客户端和播放器。保留登记表与配置，旧客户端持有的转发器全部释放。 |

〔逐位〕[订阅轨迹](../fixtures/backend_subscription_truth.jsonl) 的 34 步核对下一编号、持久登记、订阅编号集合、载荷与重复投递次数。先登记 tick 和特效，回放客户端内部占用 69 个编号，两个转发器得到 72、73。重订阅后每次投递可产生多次回调。强制将计数器设回 1，再用特效回调覆盖原 tick 的登记，旧 tick 转发器会调用新回调。另从 `u32::MAX` 取号，下一条得到 0。覆盖试验使用通用探针，不据此推断游戏的特定回调接受错误类型。

〔观测〕探针只替换表中回调的最终消费者。原版注册器、散列表、客户端、队列与转发器照常运行。登记后清空调用方的名字缓冲区以验证复制。Rust 与原版的散列种子不同，逐项核对同一事件的投递多重集及编号集合，不要求不同登记在同一轮取号的顺序相同。〔推断〕桶内值用 `(String, Box<dyn FnMut(&GraphwarEvent)>)` 表达，队列载荷的复核见 §108。原始字段名和类型别名未知。

### 33.2 装槽顺序与切换边界

〔逐位〕[启动轨迹](../fixtures/backend_route_truth.jsonl) 的 10 步从原版构造函数开始，核对队列标签、房名、端口、取号位置、玩家配置新增的强引用数、转发器编号和播放器存活状态。探针供应服务端端口，拦截 `0x45a340` 的连接线程启动及日志输出，网络收发另见 §27。

- 〔观测〕本地入口 `0x515590` 先检查 `+0x60` 是否等于 4，再由 `0x44f2b0` 取端口。缺任一项都不构造客户端。远端入口 `0x5159a0` 接收解析后的地址。
- 〔观测〕网络路径先构造 22 个管理器，再创建和注册录制器，连接时已登记 69 + 32 条内部订阅。替换旧客户端后才装界面转发器。初始队列已有 30（Connecting），本地路径重写默认房名并追加 22。回放不装录制器。
- 〔观测〕特殊输入让回放槽在切换到本地、远端时仍有播放器。两个入口都只替换客户端，播放器直至 `stop_client` 才释放。正常离开会话由根节点先停客户端。播放器替换的另一条路径见 §31。
- 〔观测〕复原端 `GraphwarBackend` 直接持有客户端与播放器。`LiveGameClient` 借用同一客户端并保存界面观察值。平面的 40、41、39 通过后端登记表恢复。〔观测〕后端内联槽已逐项核对，见 §49–51。开发端诊断另存于按订阅表指针索引的表中。槽位编码与编译器版本的对照见[§178](#178-开房失败后重试)。

### 33.3 复跑

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
.reference/venv/bin/python re/tools/backend_subscription_oracle.py --check
.reference/venv/bin/python re/tools/replay_player_oracle.py --check
.reference/venv/bin/python re/tools/replay_control_oracle.py --check
cargo test --offline --test backend_subscription_truth --test plane_manager_truth
cargo test --release --offline --features gdext-bindings --test backend_subscription_truth --test plane_manager_truth
cargo test --offline --features gdext-bindings --test server_gsm_slice3_truth --test wave4_slice3a_truth
```

〔观测〕按 §30.3 的命令复跑冻结语料。`fire/default` 与 `batch/default` 各命中死亡集合 366/385，`batch_conv/batch/strict` 命中 347/385。三轴各自命中内容 647/1,080、种类序列 1,075/1,080、挖洞点 207/294。各轴仍有 433 批内容差异。

## 34. 特效调度和粒子字段

### 34.1 两次订阅与跨帧状态

〔观测〕`re/tools/effect_drawer_oracle.py` 在 Linux 原版后端接入一个受控 Control。场景查找、Godot 借用与重画为替身，耗时探针返回零。`0x4e25b0` 在 `0x4e281b` 和 `0x4e28ac` 先后注册两个 24 B 捕获。vtable `0x95fb50/0x95fb78` 的 +32 指向 `0x4e2d50/0x4e2a30`。下行路径执行 `0x5041b0 → 0x3e2830 → 第 14 槽 → 0x3d3630 → 0x5153f0`。事件 44 的闭包只取 +24 的 ID，重复也入队。事件 0 的闭包对每组调用一次 `0x4eb450`，使用缓存时钟和 1/60 秒。时钟与障碍管理器在 `ready` 有客户端时取得，之后逐帧刷新。换客户端后，在刷新前发生的 tick 仍按旧缓存处理。

〔观测〕原版节点 +0 为待处理 ID，+24 为 Godot 句柄，+48 为 64 B 桶步长的组表，+96 和 +104 为两个 Rc。复原端节点直接持有五个字段。发布绑定的组表在 +48，本机调试绑定 `Base<Control>` 占 32 B，表起点为 +56。两个 Rc 在表后 48 和 56 字节处。后端从根节点获取，诊断计数单独存放。`EffectRuntime` 仅供离线复用运算，见 [§239](#239-对象的字段位置和释放次序)。〔未知〕整个节点的二进制互换性未建立。

〔观测〕`0x4e2f80` 的 `0x3cb080` 逐个查第 14 槽。查不到或起点在未来时保留 ID。到期按这次查得的最新数据在 `0x3cb184` 调用 `0x4ea690`，即使刚到起点也调用一次 `0x4eb450`，参数为 `(now - start) / 60.0`。之后才插入或覆盖同 ID 的组。无客户端时清组，保留待处理 ID 和两个缓存。`0x4e346f` 比较时钟 Rc+64 与 10⁹，未暂停才走 `0x444200`。`0x4e35ec` 始终请求重画。另一个比较 `0x4e3667` 用 `0x19fdc0` 的 0.005 秒决定是否打印 `src/effect_drawer.rs:507`。

### 34.2 三组受控对照

〔逐位〕75 步中实际执行 15 次组构造和 62 次组步进（含构造后的快进）。在 `0x47f700` 注入相同的 64 位字，经原版浮点转换和 glibc `sincos`。复原端按 ID 排序后逐字节比较 273,152 B。每组取 ID、中心、起点与两个期限字段，每粒子取 4 个 f64、2 个 u32 和 1 个相位字节。只提交 JSONL 的元数据与 CRC，完整字段流由原版现场生成。指针、散列桶顺序、未读尾字节和生产随机种子不参与。Windows 原生三角函数保留独立入口和既有夹具。

| 种类 | 粒子数 | 每粒子随机字 | 初始 T 相对起点 | 粒子 D | 组延迟 + 组时长 |
|---|---:|---:|---:|---:|---:|
| 爆炸 | 80 | 2 | 10 | 15 | 10 + 15 |
| 死亡 | 64 | 3 | 8 | 60 | 610 + 60 |
| 火花 | 96 | 4 | 20 | 30 | 15 + 30 |
| 灰烬 | 64 | 3 | 8 | 60 | 610 + 60 |

〔观测〕暂停仅跳过组回收，手动 tick 仍积分。组过期用 u32 回绕的 `start + delay + duration <= now`。粒子本身按 `T + D >= now` 绘制。障碍命中发生在移动子步后，速度清零，坐标保留。还覆盖了到期就清除、未来与缺失记录、重复编号、跨客户端缓存、回拨与无符号回绕。〔推断〕粒子元素的原始类型名未从符号中确认，暂称 `Particle`。

### 34.3 复跑

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
tmp=$(mktemp -d)
.reference/venv/bin/python re/tools/effect_drawer_oracle.py --check --particle-bytes "$tmp/particles.bin"
GW2_PARTICLE_BYTES=$PWD/"$tmp/particles.bin" cargo test --offline --test effect_drawer_truth --test effect_drawer --test plane_drawers_slice2_truth
GW2_PARTICLE_BYTES=$PWD/"$tmp/particles.bin" cargo test --release --offline --features gdext-bindings --test effect_drawer_truth
cargo build --offline --features gdext-bindings
cp "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so" client/libgw2_rebuild.so
python3 re/tools/live_replay_check.py
```

实机场景检查的观察点见 [16-client.md](16-client.md) §18.1。三轴命令和冻结语料口径见 §10。

## 35. 七种粒子相位的绘制参数

### 35.1 观察范围

〔观测〕`re/tools/effect_draw_oracle.py` 复用 §34 的原版后端，执行 `EffectDrawer::draw 0x4e1520`。初始无客户端时不发调用，打开后即使绘制器的时钟缓存仍为空也能发出变换。停止后到下一帧清组之前仍不发调用。六种队伍输入经 `0x4be6e0` 真查表，`0x4e17c0` 设置变换后在 `0x4e17f7` 重新查询当前客户端的时钟。棋盘宽高固定为 712.25 和 427.75，视角改变 X 符号，Y 始终取负。

〔逐位〕向同一组按相位 0 到 6 依次写入受控粒子。44 行涵盖 6 种队伍状态、12 种到期边界、8 种几何输入和 18 种距离取值。`fixtures/effect_draw_truth.jsonl` 比较 331 条调用中的 3,008 个 f32 参数位型，含 44 次变换、164 个圆、82 条线、41 个三角形。原版在 `0x8870b0` 执行向量归一化。对照包含零速度、负零、平方下溢或上溢、时长为零、无符号回绕和距离阈值相邻值。

〔观测〕Godot 数组构造、push、绘制和释放边界由探针承接。三角形按 `0x4e1b22/55/88` 和 `0x4e1c22/5e/9a` 的真实追加实参记录，最终调用 `0x4e1d8f`。圆的 filled 为真，圆和线均关闭抗锯齿，线宽参数为 −1。〔未知〕后端三角剖分、混色和跨组遮挡像素未在这里验证。

### 35.2 颜色和几何

- 〔逐位〕相位 0 圆半径 0.05，RGB 为 (0.6, 0.2, 0.1)。相位 2、3、6 半径 0.06，前两种 RGB 为 (0.7, 0, 0)，后一种为 (0.1, 0.1, 0.1)。小圆和三角形的初始透明度为 0.9，大圆为 0.7。超过 T 后，用 `max(0, 1 − (now − T) / D)` 乘初始透明度。`0x4e1bcd` 的除数是 D。
- 〔观测〕相位 1 三角形尖端在粒子位置 P，两个底角为组中心 C 加上 `P−C` 的左右单位法向量乘 0.2。P 与 C 重合时，原版仍提交三点。尖端 RGB 为 (1, 0.8, 0)，两个底角为 (1, 0.3, 0)。
- 〔观测〕相位 4、5 沿速度单位向量画长 0.2 的线，零速度时两个端点相同。RGB 为 (0.9, 0.6, 0.1)。`0x4e2030` 用 f64 距离平方与 `0x19f2a0` 的 `0x3ff0000010000000` 比较。大于阈值时以 f32 计算 `max(0, 2 − distance²)`，否则透明度为 1。

### 35.3 复跑

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
.reference/venv/bin/python re/tools/effect_draw_oracle.py --check
.reference/venv/bin/python re/tools/draw_util_oracle.py --check
cargo test --offline --test effect_draw_truth --test plane_manager_truth --test effect_drawer
cargo test --release --offline --features gdext-bindings --test effect_draw_truth
cargo build --offline --features gdext-bindings
cp "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so" client/libgw2_rebuild.so
.reference/godot/Godot_v4.7.2-stable_linux.x86_64 --headless --path client --script res://tools/draw_classes_check.gd
```

## 36. 准备页的聊天与状态回调

### 36.1 从注册到派发

〔观测〕`re/tools/setup_control_oracle.py` 在原版 Linux 映像执行 `GraphwarSetupControl::ready`（`0x4cf670`）。替身提供节点查找、Gd 借用、信号连接与贴图句柄，记录引擎调用。用原版 `0x47ea80` 计算聊天贴图表的哈希。直接读取七个按钮 `+0x40` 的闭包表，再读取后端登记的事件名和 vtable。先注册，再创建客户端。用 `0x5041b0` 解码事件，经 `0x3d3530 → 0x3d3630` 投递，期间不替换后端代理或回调体。每次 `state` 或 `chat` 操作前将相应刷新位清零，用于区分本次写入和旧值。此试验不测构造器默认值。

| 注册来源 | vtable 的 +32 槽所指入口 | 捕获大小 | 实际落点 |
|---|---|---|---|
| `0x4d047b / 0x4d068d`，`0x95f428` | `0x4d1f10` | 56 B | `GraphwarSetupControl::on_chat_button_pressed` |
| `0x4d0a7b`，`0x95f3a8` | `0x4d2f70` | 24 B | `GraphwarSetupControl::on_game_state_info_event` |
| `0x4d0cde`，`0x95f3d0` | `0x4d2600` | 96 B | `GraphwarSetupControl::on_chat_message_event` |

〔观测〕坐标轴、函数、回合、时间、锁五个按钮分别指向 `0x4d1e60 / 0x4d2550 / 0x4d1d50 / 0x4d1ca0 / 0x4d1e00`，各捕获 8 B。本节只记录这五个入口的注册。按下后的请求和可重复调用的条件见[§66](#66-准备页请求与按钮闭包入口)。原版 `0x4cf8e9 / 0x4cf96f / 0x4d09ba` 的信号源分别为房名框、准备页自身、聊天输入框。

### 36.2 三态图标和两条订阅

〔逐位〕`fixtures/setup_control_truth.jsonl` 的 6 种节点组合共 88 步。`tests/setup_control_truth.rs` 逐步比对原版写出的图标键、可见性、刷新位和消息内容。消息向量位于 `+0x140`，元素 56 B。`0x4d272b..0x4d275b` 写入发送者 `+0`、尚未缓存的名称 `+8` 和正文 `+32`。只比较有效字段，不比较分配地址、填充或未初始化的 `None` 载荷。

- 事件 30 只有 `Setup` 会在 `0x4d3010` 置 `+0x1f4`。覆盖全部 8 种状态。两条订阅互换事件变体，均在原版触发 `explicit panic`。
- 事件 71 追加消息后置 `+0x1f3`。仅当 `+0x1f6 == 0` 时，依次给存在的两枚按钮写键 2，再写状态 2。两个按钮都缺席仍写状态。重复未读或打开期间只追加消息。
- `0x4d1f94` 按 `旧值 != 1` 计算是否打开，只写按下的按钮。`0x4d21d8` 写状态，`0x4d2266` 再设弹窗可见性。`0x4c1ae0` 清空 `ChatBox`、复位双图标和状态、隐藏弹窗，消息向量保持原值。

〔观测〕实机保留一份节点状态。按键直接进入节点，当前客户端借后端代理通知两条订阅。根节点消耗网络观测副本时不再重复派发。`re/tools/live_replay_check.py` 以两次回放客户端安装检查每次收到两条消息，交替点击两枚真实按钮，并核对按键返回时的图标和弹窗。`client/tools/selftest.gd` 另检查实际网络回送。Godot 的视图句柄仍在适配器，捕获布局与原版尚未逐字节对齐。

### 36.3 复跑

```bash
.reference/venv/bin/python re/tools/setup_control_oracle.py --check
cargo test --offline --test setup_control_truth
cargo build --offline --features gdext-bindings
cp "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so" client/libgw2_rebuild.so
python3 re/tools/live_replay_check.py
```

## 37. 更新函数与提前提交

### 37.1 两份名单和两种事件顺序

〔观测〕Linux `0x3dee00` 检查请求者的连接。把同一名玩家的提交从连接 12 改由所属连接 11 发送，前者无事件，后者经过下列分支。地址均为 ELF RVA。

- **更新文本**。`0x475f50` 在 `0x475f6c` 检查状态 2，才经 `0x46ce20`、`0x46e580` 取得回合表和士兵表。`0x463460` 取得当前回合士兵。遇到所属士兵时才在 `0x4760c7` 取得函数管理器，`0x476106` 写入原文。事件 35 出现时第 13、5 槽为共享借用，第 8 槽为独占借用。重复文本、空串和未闭合的表达式均能更新，待提交表保持不变。这里不裁决后续求值。
- **提交**。Linux `0x4754c0` 和 Android `0x4ab6c8` 均先检查状态 2，再从第 5 槽查归属。`0x475514 → 0x3caa20` 对应 `0x4ab718 → 0x3bc2cc`，后者具名为 `Vec::retain`。对 `self+0x48` 原地筛选，匹配一次便发一条 33，重复项各发一次。未知 ID 和其他玩家的项保持原顺序。Linux `0x3cabc4/0x3cacb8 → [0x9bac80] → 0x3d3530` 入队时士兵表借用计数为 1，队列为 −1。`0x475519..0x47552c` 在剩余长度为零且角色是服务端时直接进入 `0x470eb0`，包括传入空表的情形。
- **到期**。`0x470f1f..0x470fa8` 先发 30（`CalculatingResults`），再发剩余的 33 并清空向量，保留缓冲区。手动提交最后一项时先发 33，再发 30。两条路径都能在同一拍进入同步。

〔观测〕`fixtures/function_request_truth.jsonl` 记录 36 种提交、3 种直接结算和 90 种文本更新。提交在两份原版执行，Android 追到 `0x4a7160` 入口，Linux 继续走完空房间的计算。直接结算和更新仅测 Linux。同时回合的更新按士兵归属比较，散列表枚举次序不作跨进程承诺。`fixtures/function_coverage.tsv` 中 `0x3caa20` 的 hyb 候选名仍是旧工具预测。已依原有 N1 规则排除标准库实例，F1 数不变。

### 37.2 截止前一拍与确认延迟

〔观测〕`fixtures/early_submit_truth.jsonl` 由 Linux 原版双人房间生成，起点 100，注入截止 105，函数 `x-x`，相同墙面和初始位置。两连接都立即确认时，在 104 提交与等到 105 自动结算分别从 234 和 235 开始下一回合。把连接 12 的确认延至 126，连接 11 重复确认不会使状态越过同步。下一回合从 256 开始。三条记录的下一次绝对截止分别为 3834、3835、3856。这里只测得该布置在进入执行后再过 130 拍开始下一回合。

〔观测〕战役第 0 关沿用 `campaign_cycle_truth.jsonl` 第一条原版记录。第 3 拍两次 `0x3dee00` 分别进入更新和提交，随后经过 `0x3caa20 → 0x470eb0 → 0x3c2bc0 → 0x4780c0`，转入同步。第 4 拍确认走 `0x472470`，第 270 拍从 `0x4759f0` 经 `0x4780c0` 回到等待，发送 `EndOfTurnInfo{0,TimerInf}`。下一发于 271 提交，272 确认，538 结束关卡。补充的 21 关输入和回合末分支对照见[§334](#334-同步期间补交与战役回合上限)。

### 37.3 复跑

```bash
.reference/venv/bin/python re/tools/function_request_oracle.py --check
.reference/venv/bin/python re/tools/campaign_cycle_oracle.py --check
cargo test --offline --test function_request_truth --test room_cycle_truth --test gsm_c2s_e2e_truth --test campaign_cycle_truth
```

## 38. 服务端线程与时钟

### 38.1 从端口上报到停机

〔观测〕`re/tools/server_loop_oracle.py` 从 Linux `0x4500c0` 构造 20 槽服务端，接管端口回报、命令通道、系统时间、休眠和流的系统调用。由原版自行选择执行哪条分支，直到最后一次事件处理返回 `0x4527a1`。脚本没有预先派发 `Setup`。原版控制流和对应观测点如下。

| 位置 | 结果 |
|---|---|
| `0x451a99` | 上报端口，初始 `GameStateInfo(Setup)` 在队列里。此刻不能假定房间快照已填好。 |
| `0x451b69 → 0x451ba3 → 0x519450` | 每轮重新取得第 1 槽并独占借用。只有 `now − base > elapsed + 16,666,666 ns` 才到期。 |
| `0x451bd3 → 0x519840` | 到期时累计时间先加一步。`0x51987b` 自增，`0x51987d` 把 32 位计数写回时钟数据 `+0x40`。`0x5198af` 发布 0，计数是 60 的倍数时 `0x5198eb` 再发布 1，含回绕到 0。 |
| `0x451bdf → [0x9baef8] → 0x3d3630` | 释放时钟借用后处理队列。`0x451c0b` 再取时钟读当前计数。每 300 拍在 `0x45250c` 查玩家数，有人时还走 `0x45258a` 和 `0x4525c6` 取得连接与状态管理器。空房从 599 走到 600 时，房间更新位保持为零。 |
| `0x451c95 → 0x3faf60` | 未到期才读控制命令，直到通道暂空或发送端断开（见[§233](#233-本机服务端重启与关房)）。`stop` 只将 `running` 清零，同批后续命令仍生效。`level_` 无连接时跳过。 |
| `0x4524da → 0x519450` | 排空命令后再次独占借用时钟。已超时则回到循环判断，否则在 `0x4524f0` 按余量休眠，含零和已收到停止命令的情形。此处没有额外派发。 |
| `0x45271a → 0x45278e → 0x45279b` | 写停止日志、移除所有玩家、处理队列。未发生过 tick 就停止时，初始 `Setup` 也在此时派发。 |

〔观测〕从计数零连续补 600 拍。一次把单调时钟拨到 `600 × 16,666,666 + 1 ns` 并同时送入 `stop`，不再改变时钟。原版先调用 600 次 `tick`，每拍都派发，随后才读停止命令。累计量是 9,999,999,600 ns，最后请求休眠 16,666,665 ns。10 次 `TickRequest` 是本地入队记录，不能据此声称服务端向网络发送了 10 个请求。

### 38.2 重置模式

〔观测〕房名有两个存储位置。构造后 `GameServerData+0` 为空，第 7 槽的房名为 `Graphwar Game`。`name_` 把后缀写进两处，接受空串和 UTF-8。`reset_modes` 按下列顺序写入。

1. `0x451e78 / 0x451ec6 / 0x451f14 / 0x451f43` 发布 `Timer1m`、`EveryUnit`、`NormalFunction` 和 `SequentialTurns`。
2. `0x451f5b` 仅把时钟计数清零。在 `catchup` 中已累计的 33,333,332 ns 仍保留。下一拍把计数推进到 1，累计量推进到 49,999,998 ns。
3. `0x451fbb / 0x452081 / 0x4520ea` 发布 `Setup`、从 `GameServerData+0` 取出的名字和解锁。`reset` 样本预置的待提交与待同步 ID、部分命中重置标志、返回准备室时刻和回合上限均保持原值。

〔观测〕`fixtures/server_loop_truth.jsonl` 有 9 段运行、26 次循环，含停机共 78 条出队事件。逐轮核对命令、两次读钟分支、休眠参数、计数、累计量、队列长度、房间更新标记和事件载荷。`join` 对新连接独立订阅者的快照和停机时玩家移除后的递归通知按多重集比较。其余序列保留顺序。〔未知〕真实线程唤醒抖动，及并发写入命令恰好落在哪次读取。

### 38.3 复跑

```bash
.reference/venv/bin/python re/tools/server_loop_oracle.py --check
.reference/venv/bin/python re/tools/server_connection_oracle.py --check
cargo test --offline --test server_loop_truth --test server_connection_truth
cargo test --offline --features gdext-bindings --test server_gsm_slice3_truth --test wave4_slice3a_truth
```

## 39. 轨迹采样与函数修正

〔观测〕Android 2.0.60 `.symtab` 与 Linux 的地址配对见 `fixtures/sym_match.tsv` 和 `fixtures/denom_drawers_math_anchors.tsv`。三条函数均归 `GraphwarShotCalculator`，均无项目 `Location`。故本次调整了函数体、入参和调用关系，527 个可按行号归属的函数分母保持原值。

| 操作 | Linux | Android |
|---|---|---|
| 采样入口 | `0x3c2530`，槽 `0x9bac98` | `0x3b5374` |
| 普通模式全步、半步求值 | `0x3c2990 / 0x3c2a1c` | `0x3b5618 / 0x3b5664` |
| 半步弦长比较 | `0x3c2a43` | `0x3b567c` |
| 微分方程首斜率 | `0x3c262f` | `0x3b5430` |
| 每次重试的其余三次求值 | `0x3c26f0 / 0x3c2734 / 0x3c276f` | `0x3b54a4 / 0x3b54cc / 0x3b54f0` |
| 补括号与拼接 | `0x3c5c50` | `0x3b79a8` |
| 偏移后缀 | `0x3c5f70`，槽 `0x9bacf0` | `0x3b7c70` |

〔观测〕Linux `0x3c255d..0x3c259b` 先给空向量写入起点，初始占位指针为 8，第一次分配容量为 4。`0x3c25bd..0x3c25f1` 在这之后计算新点预算。普通模式的半步和微分方程首斜率位置可从两平台的调用次数区分。`fixtures/sampler_truth.jsonl` 记录了 90 组的各调用点计数、容量、寄存器输入与点列摘要，含两组双向的半步 `NaN`，见[路径采样 §5](04-path-sampling.md#5-验证结果与已知边界)。

〔逐位〕以原版解析文本，记录每次顶层求值的 `(x,y,dy)` 三个双精度数，再记录原版输出的点列。普通模式全步 3,070 次、半步 532 次，微分方程 `k1` 352 次、其余三项各 2,866 次。Linux 的 `12,552 × 24 + 504 × 16 = 309,312` 字节与本机 Rust 调试版、优化版逐字节一致。两原版的所有输出点、容量及调用次数相同。仅两例 `step=+∞` 的微分方程求值输入存在差异，每例 300 个 NaN 的符号位相反，Linux 为 `fff8000000000000`，Android 为 `7ff8000000000000`，两份摘要分列保存。

〔观测〕Linux `0x3c5e3d..0x3c5e68` 先复制原文，`0x3c5e90..0x3c5ec3` 逐个补右括号。`0x3c5d9a` 用原文调用后缀函数，后者在 `0x3c6043` 比较符号，格式化数值后追加至三字节前缀。`0x3c5eef` 是拼入后缀时的扩容路径。长度为 80 的原文追加后容量为 160，18 个左括号接 `x` 的样本先从 19 扩至 38，再到 76。

〔逐位〕`fixtures/correction_string_truth.jsonl` 逐条保留 50 组完整输出文本和容量。合法方向位两平台一致。另有两组原始寄存器探针超出 Rust `bool` 值域。`0x100` 在 Linux 只读低字节，在 Android `0x3b7d00` 比较整个 `w21`，分别给出 ` + 2.402` 和 ` + 3.598`。Rust 测试只传入各自对应的合法布尔值。

〔推断〕采样入口按指向单个 24 字节 `MathFunction` 的引用传参。修正入口从同一地址读取两个连续 `f64`，以 `&[f64; 2]` 表示。原始源码中起点类型的拼法未知。离线工具保留 `graphwar_path_calculator::calculate` 入口。普通对局先修正文本再解析，直调 `shot_points` 的全精度偏移选项与实战的三位小数有别。

在仓库根目录运行，原始字节只写入临时目录。下面两次 Rust 命令均读取原始字节验证。

```bash
export GW2_SAMPLER_BYTES="$(mktemp)"
.reference/venv/bin/python re/tools/sampler_oracle.py --check
cargo test --offline --lib _scaffold::sampler
cargo test --offline --release --lib _scaffold::sampler
```

## 40. 词元枚举与递归打印

〔观测〕原版的诊断格式化函数以判别值选择名称。Linux 的相对跳转表在 `0x1c1ea8`，`0x4800c5` 通过 `+8` 读取 `CONST` 的浮点载荷。Android 的表在 `0x19b746`。按只读区的字符串排列顺序会漏掉 `SUBTRACT`、`MULTIPLY`、`SQRT` 等名称。`fixtures/function_token_truth.jsonl` 按编号记录实际输出，含 `CONST(-0.0)`、`CONST(inf)` 和两种括号。

| 操作 | Linux x86-64 | Android arm64 |
|---|---|---|
| 单词元求值、递归求值 | `0x4eb920`、`0x4eb9d0` | `0x44520c`、`0x4452d4` |
| 上述两处的报错调用 | `0x4eb9c5`、`0x4ebbda` | `0x4452d0`、`0x445528` |
| 词元诊断回调、分配字符串 | `0x47ffb0`、`0x91ded0` | `0x3c10fc`、`0x82fa28` |
| 转文本入口、返回、报错调用 | `0x4ec160`、`0x4ece6c`、`0x4ece9b` | `0x445a38`、`0x446504`、`0x446530` |

〔逐位〕82 个单词元样本中，80 个数值结果取自本机 CPU 上的 Linux 原版。模拟器遇到的差异另列。Linux 的 `log(0)` 和 `ln(0)` 在模拟器中为正 NaN，而本机为负无穷。Android 模拟结果中 `0/0`、`sqrt(-1)` 和 `ln(-1)` 的 NaN 符号位与本机 Linux 不同。〔未知〕模拟器对外部数学函数的转接无法证明 Android 设备上系统库的具体返回位串。

〔逐位〕只有两个括号会真正走到求值错误分支，递归入口先消耗一个词元。脚本在进入 panic 运行时之前检查传参，包括指向该词元的引用、模板、回调与 `src/math_function.rs:184:24`。其余变体由脚本主动传入同一模板与回调以核对名称，不代表它们也会触发错误。

〔观测〕转文本时，两个构建的头三个参数依次是返回槽、函数对象和可变游标，arm64 在这里使用 `x0` 传返回槽。每次递归返回独立的 `String`。Linux 的 `0x4eccb3` 是 `0x4ec160` 内部的 Ghidra 切段。〔逐位〕把 `fixtures/to_text.tsv` 中 1,032 条和 17 个边界输入交给两个构建，按返回顺序比较每次的起止下标、容量和 UTF-8 文本。`fixtures/function_string_truth.jsonl` 共 5,065 次正常子树返回，4 个输入另有 `src/math_function.rs:285:28` 的报错。越界返回零容量空串且游标不动。部分子树已返回再遇到错误时，保留这些子树的记录。

〔观测〕Linux `GraphwarComputerPlayerManager::handle_tick` 在 `0x478727` 传入本轮首个体。已有该士兵的记录时，`0x4789b3` 和 `0x4789dc` 依次传旧、新优胜个体。探针在每处调用前检查游标为零，旧对象与本轮对象不同，最后一次的指针与首次相同。三个调用点均通往 `0x4ec160`。不同常数打印成同一文本的案例见 [电脑玩家](13-ai.md)。

〔推断〕用带数据的枚举和按值返回的 `String` 表达上述布局。原版是否使用显式 `repr`、如何派生格式化实现及局部变量名均未知。复跑命令如下。

```bash
.reference/venv/bin/python re/tools/function_token_oracle.py --check
.reference/venv/bin/python re/tools/computer_player_oracle.py --check
cargo test --offline --test function_token_truth --test to_text --test computer_player_truth
cargo test --offline --lib recursive_strings_match_every_original_return
cargo test --offline --release --test function_token_truth
cargo test --offline --release --lib recursive_strings_match_every_original_return
```

## 41. Windows 公式入口与浮点环境

〔观测〕`tests/support/windows_function.rs` 在加载前校验 Windows 2.0.60 DLL 的 SHA-256（`ab490af6…b69fb8`）。下列地址为 PE 的 RVA，已将 COFF 节内偏移加上 `.text` 的 `0x1000`。输入文本由原版 `0x1e3150` 分配并交给解析器消费，原版返回的缓冲区由 `0x1e3160` 释放。候选与原版的内存独立。词元只比较判别值以及 `CONST` 的有效载荷。

| 原版入口 | Windows RVA | 直接核对的内容 |
|---|---|---|
| `FunctionToken::precedes` | `0x4a330` | `0x14ce994` 表的 20 × 20 有序对，严格小于的 152 对返回真 |
| `MathFunction::new`、`evaluate` | `0x2ead0`、`0x2f4f0` | 7,106 个构造输入和 16,821 个去重回放输入，每个 7 组参数。另用 `eval.tsv` 的 70 组输入核对零游标入口 |
| `MathFunction::evaluate_token` | `0x2cab0` | 取 `windows_math_truth.tsv` 的全部 30,106 组输入，直接走算子分派 |
| `MathFunction::simplify`、`to_string` | `0x2f520`、`0x2f550` | `to_text.tsv` 的 1,032 个输入加 6 个边界例子，比较输出序列、文本、长度和容量 |
| `GraphwarShotCalculator::calculate_function_offset` | `0x120410` | 上述 1,038 个输入各取 3 个起点、两个方向，共 6,228 次 |
| `MathFunction::add_offset`、`remove_offset` | `0x2c920`、`0x2c9b0` | 在原版分配的向量上逐次追加 `3.125`、`-0.0` 和 `-17.0625`，每次比较词元、容量和求值位串，最后移除偏移再比较向量 |
| `GraphwarShotCalculator::calculate_function` | `0x11d000` | `path.tsv` 224 条曲线，13,511 个点的横纵坐标位串及向量容量 |

〔观测〕`0x2f507`、`0x2f536`、`0x2f566` 分别把从零开始的游标交给 `0x2cbd0`、`0x2ce80` 和 `0x2d420`。`0x2c95f` 写入首项 `ADD`，`0x2c983` 写入末尾 `CONST`。复原时把这几个具名入口接到词元转换、采样与电脑评分。Linux 和 Android 上的内联片段不另算为新的独立函数。

〔逐位〕本机 AMD Ryzen 9 7945HX、Wine 11.23、Windows GNU 目标。原先的 Windows 构建经默认数学库计算，`ln(-2)` 的 NaN 符号位与原版相反，且 `path.tsv` 的零基序号 64、66、71 三条正弦曲线有坐标差异。在 Windows x64 的正式求值路径使用 `compat/math/windows_math.rs` 后，控制字 `0x037f` 和 `0x027f` 下，同一进程内上表每项与原版一致。构造矩阵有 49,742 次求值，真实回放文本有 117,747 次。控制字在测试结束后还原。

〔观测〕另外将原版 DLL 本次输出与**历史 Windows 真机夹具**比较，保留两组结果。控制字 `0x037f` 时 `sin`、`cos` 各相差 1,216 条，`exp` 相差 472 条，`pow` 相差 1,948 条。切换至历史记录注明的 `0x027f` 后，这四项全部一致。其余三项在两种精度下都仍有 139 条差异，分为 `ln` 1 条、`log10` 66 条、`tan` 72 条。同一物理 CPU 上的 Windows 11 客体只保留了其中的 `ln` 差异，见 [验证 §137](06-verification.md#137-windows-11-与-wine-的同机数值对照)。历史夹具保持原样。

先按 [构建 §4](18-build.md) 配好 Windows 目标、`WIN` 和运行库。下面的测试需要本地原版 DLL 和冻结快照。交叉编译在 Linux 上进行，Wine 从仓库根目录启动。

```bash
.reference/venv/bin/python re/tools/math_function_oracle.py --check
cargo test --release --offline --target x86_64-pc-windows-gnu --test function_token_truth --no-run
wine "$WIN"/deps/function_token_truth-*.exe --include-ignored --nocapture
```

在原生 Windows x64 上可以直接运行 `cargo test --release --offline --test function_token_truth -- --include-ignored --nocapture`。日志中 `archived vs runtime` 表示真机夹具和本次原版 DLL 的差异，`candidate vs runtime` 表示复原程序和本次原版 DLL 的差异，后者必须为空。

## 42. 从行号归属核对到实际入口

〔观测〕`fixtures/global_triage_entry_plan.txt` 与 `fixtures/global_triage_entries.tsv` 记录 Linux 区间、Android 同名符号、执行脚本和 527 中的预期地址。固定 13,263 个 Ghidra 起点。先验证 `0x3c262f` 调用 `0x4eb9d0`、`0x3c30c1` 引用槽 `0x9bac98` 且重定位到 `0x3c2530`，再核对 FDE 边界、独立调用、重定位和区间外跳入。每个区间与 Android 源码组、Rust 同名类型的函数体交叉核对。分类只使用已登记的原版执行记录。

| 区间 | 计入实现的地址 | 其余起点的处理 |
|---|---|---|
| 采样、两种修正、词元构造、特效步进和三个随机化入口 | 无项目行号的 8 个实际入口 | 特效步进有 9 个内部分段 |
| `evaluate_token`、`evaluate_recursive` | `0x4eb920`、`0x4eb9d0` | `0x4eb94b`、`0x4ebb68` 是 527 里的切段，再有 2 个内部分段 |
| `remove_offset`、`to_string_recursive` | 保留原 F1 位置 `0x4eb86a`、`0x4eccb3` | `0x4eb830`、`0x4ec160` 标明对应关系，另有 33 个内部分段 |
| `simplify_recursive` | `0x4ebbe0` 原有 F1 | 3 个内部分段 |

〔逐位〕`re/tools/function_token_oracle.py` 从 Linux `0x4eb830` 和 Android `0x44510c` 直接传入 109 个向量，含缺操作数、嵌套加减、负零、括号和尾随词元。两边都保留分配地址和容量，有 33 个向量改变，3 个在读取括号时走到求值器的错误分支。`tests/function_token_truth.rs` 比较结果标签、常数位串、分配是否保持和错误分支。对无载荷的枚举成员不读取未初始化内存。Windows 独立执行见 §41。其余函数的范围见 §17、§34、§39–40、`re/tools/simplify_truth.py` 与 `re/tools/math_function_oracle.py`。

〔观测〕与 `81c8950` 的全局表比较，238 行有字段变化。101 条 F3 改用当前排除台账，69 条旧 F2 已是 F1，另 6 条成为 F1，3 行受推断传播影响，59 行来自区间核对。历史 T82 控制表实际读到 143 个地址，其中 89 个同类、52 个已有实现、2 个是切段。旧模块表漏掉的 10 条 GDExtension 记录已补齐。模块表中 `lin_F3` 共 101 条，`lin_F3_real` 为零。历史快照 `global_triage_refresh_diff.tsv` 保留。

〔推断〕在 `6b94cd6`，全局表的 `implemented` 436 条含 426 条 F1 和 10 个独立入口。其余类别为 `real-missing` 439、`unknown` 3,135、`na:std-mono` 1,495、`na:gdext-glue` 1,497、`na:other` 6,261。布局和邻居推断仍混在这些类别中，尤其不能把 439 当成确有缺口的源码函数数。一个源码函数可以有多份机器码。`GraphwarNodes` 泛型归属争议见 [C-20](CONFLICTS.md)。

〔未知〕不在入口表内的函数不依赖邻近 FDE 自动归并。`fixtures/denom_drawers_math_anchors.tsv` 中的 `landing` 只记录落点。两条实体绘制和两条平面更新在 §43 另做节点写入核对。

复跑时先生成现行的 `function_coverage.tsv` 和 `denom_outside.tsv`。两项控制分别只关闭 T93 和入口核对。自检逐列比较完整 13,263 行，也会从结果反查每个区间是否恰有一个实现代表。

```bash
PY=.reference/venv/bin/python
$PY re/tools/global_triage.py --control
$PY re/tools/global_triage.py --android-census
$PY re/tools/global_triage.py --no-manual --out /tmp/no-t93.tsv
$PY re/tools/global_triage.py --no-entries --out /tmp/no-entries.tsv
$PY re/tools/global_triage.py
$PY re/tools/global_triage.py --self-check --baseline /tmp/no-t93.tsv --entries-baseline /tmp/no-entries.tsv
$PY re/tools/test_global_triage.py
$PY re/tools/function_token_oracle.py --check
cargo test --offline --test function_token_truth
```

## 43. 实体绘制与清场的原版调用

〔观测〕Linux 与 Android 的地址配对见 `fixtures/denom_drawers_math_anchors.tsv` 的 E1、E2、P1、P2。按 §42 的办法对照 `6b94cd6`，只有这四个 Linux 起点从 `na:gdext-glue` 移入 `implemented`。该类在 `7be9c70` 为 440 行，其中 426 行有项目行号归属，12 行无行号，2 行的行号落在独立切段。内部重复分段 47 行，已有实现代表的分段 2 行。原有 527 分母与 82 个模块均不变。

| Linux 范围（右端不含） | Android 入口 | 原版调用与核对范围 |
|---|---|---|
| `0x4b9810..0x4b9a6f` | `0x4bf690` | `process` 直接调用 `update_name_label`。记录 `modulate`、位置与显隐 |
| `0x4b9a70..0x4b9e63` | `0x4bf880` | `draw` 三次调用 `draw_offset_triangle`。记录三角形的坐标与顶点颜色 |
| `0x4bded0..0x4be270` | `0x4c3408` | `clear_state`，实体置脏、效果表、曲线释放、脏矩形 |
| `0x4be270..0x4be3d1` | `0x4c378c` | `update_entities`，只将实体绘制器 `+0x108` 写为 1 |

〔逐位〕Linux `0x4b2890` 读取真实客户端管理器。`entity_ring_truth.jsonl` 的 30 帧覆盖两种回合模式、分别提交、重复提交、同步、死亡与重新进入等待。对拍圆弧和三角形的浮点实参及各 ID 的计时表。`0x4b4b60` 和 `0x4ba4a0` 分别生成 `entity_layout_truth.jsonl` 的 17 组布局和 `entity_label_truth.jsonl` 的 12 组标签调用。固定控件最小尺寸与贴图宽度，比较每次写入的顺序、浮点实参及文本。前两行只执行 Linux 端，Android 地址来自符号配对。

〔逐位〕`plane_state_truth.jsonl` 的 20 组同时执行两平台原码，比较调用次序、标志、矩形内容、容器长度与容量、哈希种子变化和待处理项。释放前后的裸地址不跨进程比较。以上均在引擎调用边界记录，未作像素等价断言。实机节点接线另由 `entity_replay_check.gd` 走合成回放验证，机制与剩余差异见 [客户端](16-client.md) 的“准备圈、阵亡显示和场景清理”。

复跑时先按 [构建说明](18-build.md) 将带 `gdext-bindings` 的库放到 `client/`。入口对照另跑 §42 的控制组。

```bash
PY=.reference/venv/bin/python
$PY re/tools/entity_ring_oracle.py --check
$PY re/tools/entity_layout_oracle.py --check
$PY re/tools/plane_state_oracle.py --check
cargo test --offline --test plane_drawers_slice2_truth --test entity_drawer
godot --headless --path client --script res://tools/entity_replay_check.gd
```

## 44. 音频控制器与客户端订阅

〔观测〕Linux `0x4bf550` 读五个音效流和一个 WAV，调用 `0x5238c0`。`0x5238da` 申请的 `0xf0` 字节包含 Rc 的强弱计数和 RefCell 的借用标志。构造完成时三个字分别是 `1, 6, 0`，值从分配首址 `+0x18` 开始，长度 `0xd8`。`0x523a95..0x523b13` 写入一次性队列、自身弱引用、共享纹理加载器、函数音源表、PCM、父节点、按钮、五个音效流及两个静音标志。`struct_audit2.tsv` 的 E7/E8 历史窗口命中这个父对象，保留该算法的 `unknown`。元素本身由 `0x4bed70` 构造，在 `0x4c0c70` 附近以 24 字节步长读取。发布版 64 位绑定另检查字段偏移，调试绑定可能加宽句柄。

〔观测〕`0x4bfa63..0x4bfb65` 调 `0x514b40` 注册四个弱调用者。后端表中 vtable 的 `+0x20` 是 `FnMut`，`+0x18` 是 `FnOnce`。Linux `0x4bf400/420/460/440` 经 `0x3d1df0` 依次派到 `0x4bf090/340/480` 和 `0x4bef20`。Android 四个 `FnMut` 分别是 `0x4c47cc/482c/47fc/485c`，两槽实际调用与弱引用计数见[音频订阅](#79-音频订阅和三次时钟查询)。

〔逐位〕`re/tools/audio_control_oracle.py` 执行 Linux 构造器、四个闭包、事件接收、静音和 `process`。`audio_control_truth.jsonl` 用 8 组样本、55 步对照入队内容、启动次序、清理、函数通道状态、双声道浮点位串和总线操作。用合成的 7 个 i16 输入跑原版 WAV 解码器，替代引擎对象与音频设备，在宿主执行 `expf`。静音样本用合成贴图句柄记录图标更新，真实贴图对拍见 §125。播放器调用和 PCM 位串不证明物理声卡输出、设备延迟或削波。

〔观测〕旧日志 `cov-09` 和 `cx-03` 里的 `play` 时间戳来自 `re/tools/frida_audio_map.js` 缓存的 `TickHandler::tick` 入口值。`0x519878..0x51987d` 随即递增 `+0x40`。`check_tick_source` 用四个历史激活刻各造一条水平轨迹，执行 `0x518240`、`0x3d3630`、`0x4bfe10`，分别在递增前和 `0x4c01de` 播放返回点实读时钟，得到 `615→616`、`1550→1551`、`87→88`、`3525→3526`。原始标记仍可用于事件归属，不能据此把起播条件改成 `d ≥ 0`。

〔观测〕按 §42 的办法对照 `7be9c70`，四个由字符串推断为 `na:gdext-glue` 的入口归入 `implemented`。每个区间有一次独立计数。分母仍为 13,263 个起点，444 条实现中有 426 条 F1、16 个无项目行号入口和 2 个切段入口。S3 的 49 行独立，S4 为 67 行，含上述 18 个入口及 47 + 2 个重复分段。四个闭包跳板没有另加进实现数。

| Linux | Android | 函数 | 执行对照 |
|---|---|---|---|
| `0x4bed70` | `0x4c4144` | `EffectAudioData::new` | 挂接节点、流、音量、到期刻和启动标志 |
| `0x4bf000` | `0x4c439c` | `set_hidden_muted` | 两个标志的八步交替与 Master |
| `0x4bf340` | `0x4c46f4` | `soldier_info_event` | 连续 14 个入队和本轮唯一的播放 |
| `0x4bf480` | `0x4c488c` | `entity_removed_event` | 先移除再加入，共享同一次播放机会 |

〔观测〕`re/tools/replay_roundtrip.gd` 也核对断开后的特效。`plane_state_truth.jsonl` 的两平台清场均保留待处理 ID。`effect_drawer_truth.jsonl` 的第 1 号会话中，`0x5147f0` 停客户端，`0x4e2f80` 清活动组，ID 77 仍在。重开后同 ID 再次抵达，两次构造只留下一个组。因此回读检查同时验旧粒子消失、未到期 ID 保留、下一客户端消费重复 ID 和最终清空。

```bash
.reference/venv/bin/python re/tools/audio_control_oracle.py --check
.reference/venv/bin/python re/tools/effect_drawer_oracle.py --check
.reference/venv/bin/python re/tools/plane_state_oracle.py --check
cargo test --offline --test graphwar_audio_control --test play_screen_slice1_truth --test wave3b_cutover_truth
godot --headless --path client --script res://tools/audio_replay_check.gd
python3 re/tools/live_replay_check.py
```

## 45. 函数曲线的实际渲染结果

〔观测〕`re/tools/curve_raster.py capture` 在单独的 Xvfb 中使用与 `re/tools/frame_capture.py --flow replay --seed-replays` 相同的两份回放副本。选中第一行后，原版 `GraphwarReplayPlayer::process`（Linux `0x3d7380`）返回时的 `self+0x58` 为 558。通过播放键暂停，连续读取两次，要求处理次数增加、整数 tick 与绘制参数稳定。`GraphwarPlane::draw` 在 `0x4b67ad` 取栈上 `+0x130` 的小数 tick，在 `0x4b69ec` 调 `0x498c70`。入口 `rcx` 为总长，`r8` 为当前应画的点数，`r9d` 为颜色。两次发射的起飞 tick 分别为 615 和 1550。测得点数与 `trunc(30 × (ftick − active_tick))` 一致。两次采集还都观察到 `0x498b70` 移除 230 的旧线。

〔逐位〕用冻结样本和已部署的开发端库复核 [客户端曲线选区](16-client.md#89-桌面渲染器与函数曲线的边缘覆盖) 的 RGB 摘要。`re/tools/curve_frame.gd` 通过实机回放路径载入事件，按录下的小数 tick 喂给棋盘，等渲染结束后回读视口。显式 `--compatibility` 是负对照，预期四行均报告 `edge=0 RGB=different` 并非零退出。

```bash
work=$(mktemp -d)
screen="-screen 0 1920x1160x24 -nolisten tcp"
xvfb-run -a -s "$screen" python3 re/tools/curve_raster.py check "$work/check"
xvfb-run -a -s "$screen" python3 re/tools/curve_raster.py check "$work/compat" --compatibility
```

在同一台机器重新观测原版时，按钮响应时间会改变具体暂停时刻。可用新观测的 TSV 独立复测，无需覆盖仓库基准。原版采集需要 `frida`、`xdotool` 和 ImageMagick，读取 PNG 使用带 Pillow 的系统 Python。`GW2_GAME_DIR`、`GW2_ENGINE` 和 `GW2_SNAPSHOT` 的含义与 `frame_capture.py` 相同。

```bash
xvfb-run -a -s "$screen" .reference/venv/bin/python re/tools/curve_raster.py capture "$work/original"
python3 re/tools/curve_raster.py measure "$work/original" > "$work/observed.tsv"
xvfb-run -a -s "$screen" python3 re/tools/curve_raster.py check "$work/rebuilt" --reference "$work/observed.tsv"
```

普通屏幕采集的 `manifest.json` 记录实际设备行 `renderer` 和 `msaa_2d_unsupported` 告警。原版和复原端都默认沿用项目设置。`client/tools/shots.sh` 也跟随桌面默认设置，需要兼容性对照时设置 `GW2_SHOTS_METHOD=gl_compatibility`。

## 46. 曲线的五个入口和跨发跳转

〔逐位〕`re/tools/function_drawer_oracle.py` 在同一张表上执行 Linux 的 `update_function`、`update_transform`、`update_function_fade`、`draw`、`remove_function`。保留原版哈希查找、插入、切片、颜色运算和删除，仅替换 Godot 对象及引擎调用。记录的是传给引擎的 f32 位型、读点下标和句柄操作。`0x4993c0` 的 FDE 结束于 `0x499736`，表中长度包含至 `0x499740` 的对齐。

```bash
.reference/venv/bin/python re/tools/function_drawer_oracle.py --check
cargo test --offline --test plane_drawers_slice2_truth function_drawer_matches_linux_engine_calls
cargo test --offline --test last_five fd_
```

〔观测〕按客户端说明部署当前 GDExtension 后，运行下列检查。第一项是构造回放，覆盖同刻两名士兵、士兵和所属玩家颜色冲突、缺色、管理器提前替换记录、同一士兵连续发射、回退和跨多刻推进。后两项用独立节点检查切片与绘制器生命周期。合成事件只验证接线，原版帧对照按 §45 复跑。截帧路径从上一发直接跳至下一发，途中不需要手工插入空帧。

```bash
for check in curve_replay curve_on_screen function_drawer; do
    "$GODOT" --headless --path client --script "res://tools/${check}_check.gd" || exit 1
done
```

## 47. Global 房间列表与启动参数

〔观测〕`re/tools/broker_address_oracle.py` 在 Linux 原版 `0x437ce0` 进入连接线程。桩替换的是网络、日志及其外部对象的析构。原版自己执行可选地址分支、去空白与地址解析，探针取出建连实参。`fixtures/broker_address_truth.jsonl` 含 15 组。显式地址绕过取址，5 个合法文本进入建连，其中包含 Unicode 空白、带作用域的 IPv6 以及零端口。取址或读取失败各一组，另有 7 个非法文本，均未建连。接收零端口只说明解析通过。原版调用点见[网络章节](09-network.md#42-global-broker-graphwar_server_broker_handler--server_broker_request_connection)。

〔逐位〕`re/tools/broker_cli_probe.py` 在私有 Xvfb 中用相同的 Battle 点击测试两个 Linux 客户端。本机代理不转发请求。`-- --broker-address IP:端口` 和 `-- --broker-address=IP:端口` 两种写法，两个客户端都把 `00 35` 和同一份 Linux `VersionInfo` 发往回环 TCP 端口。缺少分隔符时两者都发出 `CONNECT graphwar.com:443 HTTP/1.1`，行尾为 CR LF。这一步没有继续 TLS 握手。帮助文本仅检查原版。

在仓库根目录先部署当前扩展并导入 `client/`，运行以下离线检查。命令行对照需要 `Xvfb`、`xdotool` 和本地原版 Linux 目录。大厅检查脚本为 HTTP 地址服务、TCP 目录和游戏房间分别使用动态回环端口。

```bash
PY=.reference/venv/bin/python
$PY re/tools/broker_address_oracle.py --check
$PY re/tools/broker_cli_probe.py
cargo test --offline --features gdext-bindings --lib broker_
cargo test --offline --test lan_broker_live_truth
GODOT=.reference/godot/Godot_v4.7.2-stable_linux.x86_64
"$GODOT" --headless --path client --script res://tools/global_broker_check.gd
```

〔观测〕`global_broker_check.gd` 通过真实按钮信号验证回包迟到、HTTP 断开或截断、地址格式错误、重复切换、首帧、房间的显示和删除、退出清理与显式直连。首次核对的 57 项已扩展，新增的线程与点击检查见 §49。Windows 首帧系统名为 `windows`。如需单独访问官方目录，清除 `GW2_BROKER_ADDR` 与 `GW2_BROKER_URL`，执行下列命令。检查要求收到至少一个房间，目录实际为空时需要人工核对。

```bash
"$GODOT" --path client --script res://tools/global_broker_check.gd -- --public
```

〔观测〕原版 Linux 含 `reqwest 0.12.5` 的构建路径。复原端锁定 `0.12.28`，Linux 使用 rustls，Windows 用系统 TLS 以保留便携 GNU 构建。〔未知〕原版与复原端在代理、证书链错误及请求超时时的全部差异。本节初测时命令行桥只接入目录地址。后续五项参数解析和两个地址的去向见 §60、§102.1 与 §156。

〔推断〕Linux `0x4581d0` 使用的 Rust 名称暂按功能写为 `get_global_server_address`。Android 对应操作在 `0x48e130` 线程体内，未找到可配对的独立同名入口。早期全局表将此项按字符串归入 `real-missing`。当前 [全局表](../fixtures/global_triage.tsv) 依据机器码执行将它登记为实现入口，原作者的命名仍待证。

〔观测〕按 §42 对照 `06ab4a1`，本次只改动 §46 已执行过的四个曲线入口。`0x498b70`、`0x499050`、`0x4992b0`、`0x4993c0` 各从 `na:gdext-glue` 归入 `implemented`。`0x498c70` 已在 527 中，维持原计数。13,263 个起点中 `implemented` 为 448 行，含 426 行 F1、20 个无项目行号入口与 2 个切段入口。S3 控制差 49 行，S4 差 71 行，后者含 22 个实现代表及 47 + 2 个重复分段。

## 48. 棋盘构造与节点释放

〔观测〕[棋盘的三个控件与两组绘制状态](16-client.md#92-棋盘的三个控件与两组绘制状态) 区分原版的 Rust 字段与 Godot 节点。以下三个探针只保存调用、数值和替身句柄。运行需要已登记的 Linux、Android 2.0.60 库和本地分析环境。`--check` 重新执行原版指令并核对入库的文本。

```bash
for script in plane_init obstacle_lifetime plane_disconnect; do
    .reference/venv/bin/python "tools/${script}_oracle.py" --check || exit 1
done
cargo test --offline --test plane_drawers_slice2_truth
```

- 〔逐位〕[plane_init_truth.jsonl](../fixtures/plane_init_truth.jsonl) 的四行由 Linux `0x4b7380` 和 Android `0x4bd73c` 分别产生，两端记录全部相等才写出。预填 `0xa5` 后核对构造结果，包括起初为空的纹理、精灵和曲线表。随后分别在原对象 `+0x80` 调用 `0x498c70 / 0x390b40`，检查零点和一点的两次更新共用首条线。引擎操作与线程本地哈希种子由探针提供。
- 〔观测〕[obstacle_lifetime_truth.jsonl](../fixtures/obstacle_lifetime_truth.jsonl) 在精简的 256 字节掩膜上运行 Linux `0x3ee190`，首次普通和首次镜像各三次，第二次反转镜像、第三次还原。记录构造、更新、父子关系、位置及缩放实参。引擎上传和句柄操作由探针替换，掩膜写入和完整画布的边界另见 §12 与[障碍事件](08-plane.md#6-从障碍事件到局部像素刷新)。
- 〔逐位〕[plane_disconnect_truth.jsonl](../fixtures/plane_disconnect_truth.jsonl) 从真实初始化得到第一条线，再令后端客户端槽为空。四次执行 Linux `0x4b5df0`，进入时分别有 1、0、2、0 条线，其中第三帧有一条空线。用 712.25 × 427.75 的尺寸核对 f32 位模式、`queue_free` 调用及清表后的长度。表内遍历顺序取决于哈希种子。

〔观测〕部署开发端扩展后，以下脚本分别检查棋盘曲线、掩膜、回放跨发与实体层。无窗口模式可核对首建纹理和上传前的字节缓冲，更新后的真实纹理需要有渲染器的最后一条命令。核对曲线选区 RGB 的命令见 §45。

```bash
for check in function_drawer obstacle_drawer curve_replay entity_replay; do
    "$GODOT" --headless --path client --script "res://tools/${check}_check.gd" || exit 1
done
LIBGL_ALWAYS_SOFTWARE=1 xvfb-run -a "$GODOT" --display-driver x11 --rendering-method gl_compatibility \
    --audio-driver Dummy --path client --script res://tools/obstacle_drawer_check.gd
```

〔观测〕Mesa 的 `ImageTexture.get_image()` 在第二处矩形尚未提交时读到该处 alpha 为 0。提交挖洞和第二处矩形后，第一处圆心为 0，第二处圆心为 255。〔未知〕原版 Godot 内部上传实现和真正的显存传输量。

〔观测〕`0x4b7380` 和 `0x3ee190` 已经在 527 口径内，分别由 `graphwar_plane.rs` 的 `init` 和 `obstacle_drawer.rs` 的 `update` 承接。相对 `180d5e6` 复算 §42 全局台账没有分类变动。此次修正了已归属函数的字段与调用时序，没有增加入口计数。

## 49. 房间目录的连接与查表

〔观测〕`re/tools/broker_lifetime_oracle.py` 在 Linux 和 Android 运行后端、处理器和线程入口。用固定的哈希种子和模拟的线程句柄，按原版虚表执行捕获的 40 字节。连接、时钟、版本构造、发送和关闭由探针接管。`fixtures/broker_lifetime_truth.jsonl` 中 18 步的记录在两端相同。

| 动作 | Linux | Android | 核对内容 |
|---|---|---|---|
| 后端装槽 | `0x515500` | `0x4077bc` | 空槽才构造，已占用时不再启动 |
| 构造处理器 | `0x4585e0` | `0x489d64` | 80 字节共享分配，强弱计数各 1，连接为空，房间表为空 |
| 启动线程 | `0x4587f0` | `0x489fa8` | 地址选项 32 字节和共享指针 8 字节，强计数变 2，分离句柄 |
| 运行线程 | `0x43b210 → 0x437ce0` | `0x491590 → 0x48e130` | 直接地址的两种 IP 版本，非阻塞、版本发送、安装连接和释放 |
| 后端停用 | `0x5151b0 → 0x4586d0` | `0x4074f8 → 0x489e50` | 先持锁取走连接，再按引用计数决定是否销毁 |
| 释放最后一份引用 | `0x43d4f0` | `0x45f2e4` | 线程晚于停用完成时，旧连接仍被关闭 |

〔观测〕原版线程入口仍按历史跨版本名指向 `ServerBrokerRequestConnectionClient::new`。它包含内联建连过程，外层是 `GraphwarServerBrokerHandler::start` 的线程体。地址发现分支另见 §47。复原端主线程只保存一份处理器。连接错误和统计记录放在宿主诊断中。线程创建失败与连不上服务器的处理不同，见 §238。

〔观测〕`re/tools/broker_events_oracle.py` 从 Linux `0x4588d0` 经 `0x3e5a80` 到 `0x3d86a0`，接管底层流、时钟和日志，保留帧层和 JSON 解析。`fixtures/broker_events_truth.jsonl` 的 24 轮涵盖半个长度前缀、分段数据、八种对局状态、替换、移除、错误、132 条连读与断开。按每一轮的帧头读取次数、剩余字节、返回数量、表内房间与连接关闭情况对照。最后一个样本只记录意外事件进入原版断言分支。复原端将其计为异常并继续运行。

〔逐位〕`re/tools/room_lookup_oracle.py` 使用原版 `hash_one` 构造单项表，直接调用两张表的查找方法，再执行点击回调。16 组样本比较了 Linux 与 Android 的返回指针相对位置、实际查找顺序及发往通道的地址字节。数据中查找键和目标地址特意取不同值。IPv6 的端口、地址、作用域和流标记变化均导致未命中，IPv4 尾部填充不参与比较。`fixtures/room_lookup_truth.jsonl` 只含合成地址。

| 路径 | Linux | Android | 返回 |
|---|---|---|---|
| LAN | `0x4f0212 → [0x9bbbc0] → 0x457110` | `0x449174 → 0x3ddce8` | 120 字节桶内 +32 或空 |
| Global | `0x4f022c → [0x9bbbc8] → 0x458030` | `0x449188 → 0x489b98` | 104 字节桶内 +32 或空 |
| Join | `0x4f01c0` | `0x449124` | 两端均投递记录中 +24 的地址，未取到地址则不投递 |

在仓库根目录执行。客户端脚本使用本机动态端口，需要先部署本轮扩展并导入场景。

```bash
PY=.reference/venv/bin/python
$PY re/tools/broker_lifetime_oracle.py --check
$PY re/tools/broker_events_oracle.py --check
$PY re/tools/room_lookup_oracle.py --check
cargo test --offline --lib broker
cargo test --offline --test server_broker_request_connection --test graphwar_server_broker_handler --test lan_broker_live_truth
GODOT=.reference/godot/Godot_v4.7.2-stable_linux.x86_64
"$GODOT" --headless --path client --script res://tools/global_broker_check.gd
```

〔观测〕按 §42 与 `8718023` 逐行比较，新增七个没有项目行号的实现入口。两个后端入口原归为 `real-missing`，处理器查表和构造原为 `unknown`，余下三条分别来自胶水、标准库和序列化归类。13,263 个起点中 `implemented` 共 455 条，含 426 条 F1、27 个无项目行号入口和 2 个切段入口。S3 仍为 49 行，S4 为 78 行，其中另外 49 行为重复。527 行分母与 F1 数量均未变。

〔观测〕在开发端、独立 Linux 发布构建和 Wine 内的 Windows 发布构建上，目录脚本各通过 70 项。脚本故意修改行节点中的地址元数据，点击 Global 行的 Join 后，只有房间端口收到 `NewConnectionRequest`。目录端口只收到 `VersionInfo`。回环测试未访问公共服务。Windows 本机桌面环境未测。

## 50. 局域网广播器与大厅端口

〔逐位〕`re/tools/lan_lifetime_oracle.py` 使用 Linux 和 Android 原版，固定哈希种子与时钟，接管 UDP 调用并采集标准输出（§210）。两侧 38 步的调用序列、时间戳、实际发送字节、表项及待收包数一致，结果在 `fixtures/lan_lifetime_truth.jsonl`。每次有表项时也检查 `get_game_info` 返回桶内 +32 的指针。未比较内存填充、哈希桶的排列和真实系统分配的句柄号。

| 动作 | Linux | Android | 核对内容 |
|---|---|---|---|
| 安装 | `0x514ea0` | `0x407220` | 空槽才构造，绑定失败仍装入 |
| 构造 | `0x457480` | `0x3de064` | 无本机房间、起始时刻、组播目标、空表、无套接字 |
| 绑定 | `0x457600` | `0x3de19c` | 先绑定再替换，原版加组失败仍设非阻塞 |
| 写房间 | `0x4572c0` | `0x3ddeb4` | 九个入参、中文房间名、引号转义、游戏端口 |
| 更新 | `0x457790` | `0x3de310` | 一包、坏包、地址覆盖、1 秒与 10 秒两侧边界、发送及接收错误 |
| 释放 | `0x514d20` | `0x407068` | 有效句柄只关一次，释放表后可再次安装 |

〔观测〕复原端 64 位 Linux 实测内联槽大小 `0xc0`，UDP 套接字在 `+0xb8`，目的端口在目标 `SocketAddr` 内，原版偏移为 `+0x74`。房间表在 `+0x78`，同一张表从模块容器的 `+0x128` 再加 `0x78` 访问。Rust 回归在收发边界回放上述序列，另用真实回环套接字验证重绑和连续收包。原版加组与非阻塞调用的错误分支由探针注入，复原测试没有诱发实际系统设置非阻塞失败。

〔观测〕`re/tools/broker_cli_probe.py` 在独立 Xvfb 下点击两端 Battle。默认端口 42968、分开传值、等号传值三组均由空闲转为已绑定，进程结束后恢复空闲。`lan_broadcast_check.gd` 另在开发构建、Linux 发布构建和 Wine 内 Windows x64 发布构建验证退出大厅即可释放，见[客户端](16-client.md#93-local-房间发现与重入)。

`selftest.gd`、`play_flow_check.gd` 和 `replay_entity_dump.gd` 通过 `replay_samples.gd` 只读固定样本。显式 `GW2_SNAPSHOT` 应指向含时间戳文件的目录。未指定时先查冻结快照，再查本机原版存档。导出脚本另接受单文件 `GW2_REPLAY`。

```bash
PY=.reference/venv/bin/python
$PY re/tools/lan_lifetime_oracle.py --check
$PY re/tools/broker_cli_probe.py
cargo test --offline --lib graphwar_lan_broadcaster_v6
cargo test --offline --test graphwar_lan_broadcaster_v6 --test lan_broker_live_truth --test wave3c_cutover_truth
GODOT=.reference/godot/Godot_v4.7.2-stable_linux.x86_64
"$GODOT" --headless --path client --script res://tools/lan_broadcast_check.gd -- --broadcast-port=0
GW2_NET_SERVER="$CARGO_TARGET_DIR/debug/examples/serve_match" bash client/run.sh selftest
```

〔观测〕按 §42 与 `85b03e4` 逐行比较，两个原先按区域归为 `real-missing` 的后端入口转为 `entry:no-loc`。13,263 个起点中的 `implemented` 为 457 条，其中 426 条 F1、29 个无项目行号入口和 2 个切段入口。S3 为 49 行，S4 为 80 行，后者包含 49 行重复。527 行硬归属分母未变。

## 51. 本机服务端与房间广播

〔观测〕`re/tools/server_lifetime_oracle.py` 执行两个平台的构造、通道、端口回报、命令和析构路径。探针截取线程名和闭包，模拟生成、等待和释放线程句柄，拦截客户端等待及日志输出。两个平台前六例的字段值、命令内容及调用序列一致。`fixtures/server_lifetime_truth.jsonl` 另含四例只在 Linux 原版执行的工作线程。

| 调用 | Linux | Android | 核对结果 |
|---|---|---|---|
| `GraphwarGameServer::new` | `0x44f560` | `0x482cc4` | 三条空通道、两个独立的共享对象，初始房间为 Disconnected |
| `start` | `0x44f990` | `0x483090` | `room-auto` 和 `room-0` 的线程名不同，均请求系统分配端口 |
| `get_server_port` | `0x44f2b0` | `0x482a5c` | 接收端只取一次。首次成功后命中缓存，错误和断线不再等待。注入的成功值 0 也会缓存 |
| `setup_level` | `0x44f1f0` | `0x48297c` | 原样复制 UTF-8 字节，保留空串与已有前缀 |
| `stop` | `0x44f750` | `0x482e74` | 先取句柄。有发送端时发 `stop` 并等待退出，缺发送端时释放句柄 |
| `GraphwarBackend::start_server` | `0x5148a0` | `0x406c64` | 新线程先启动，替换时旧句柄直接释放 |
| `stop_server` | `0x514860` | `0x406c0c` | 停止后清空服务端槽，重复调用不再触发 join |
| `setup_level` | `0x5147b0` | `0x406b4c` | 客户端和服务端俱在时先等玩家，再传关卡键 |

〔观测〕服务端本体 128 B。`+0x00/+0x10/+0x20` 依次是命令发送、反向接收、端口接收端，另一半在 72 B 闭包的 `+16/+32/+0`。对象 `+0x48/+0x50` 和闭包 `+48/+56` 指向同两块共享内存。对象 `+0x58` 为线程句柄，`+0x70/+0x74` 为请求和已得端口，`+0x78` 是传给工作线程的布尔值。`0x5148b8` 将该值清零。复原端 64 位 Linux 的布局断言逐项检查上述偏移。

〔逐位〕连续派发 `level_1`、`raw_中文`、空串，两侧在实际出队前读到 32 B 步幅，每项前三字为容量、指针、字节长，尾字为 1。Android 的 `0x483534/0x483564` 均调用 `0x433870`，符号表在同址列出 `Channel<RxTxData>` 和 `Channel<String>` 的析构。〔推断〕复原端两向均用 24 B 的 `RxTxData(String)`。仅凭合并符号无法分辨各方向的原始类型写法。反向通道的消息含义仍未知。对象 `+0x30` 存放调用方请求的房名，见[房间命令与快照读取](#130-房间命令与快照读取)。

〔观测〕Linux 直接执行捕获的 `0x438830 → 0x4500c0`，模拟监听、TLS、时钟、熵和系统输出。省略端口、指定 0、指定 9876 的成功样本均得到 9876。注入绑定错误 98 后 `0x452a1c` 报错，未执行 `0x45271a` 的正常退出日志。房间初值和结束值用原版 `0x5060d0` 序列化，Android 构造值用 `0x46b210`。〔未知〕主线程直接丢弃仍运行的服务端后，旧线程的最终回收时刻。断开命令通道后仍轮询的实测见[§233](#233-本机服务端重启与关房)。

〔逐位〕`re/tools/backend_lan_oracle.py` 从 Linux `0x515dc0` 和 Android `0x407ef0` 进入。接管客户端单帧更新、时钟和 UDP，预置端口缓存，保留原版模块查询、状态判断、字段复制、端口读取和报文编码。两侧 12 帧中有 8 帧发送，报文字节、调用次序与 `fixtures/backend_lan_truth.jsonl` 一致。`tests/backend_lan_truth.rs` 用复原端真实 IPv6 回环接收这些报文。未在本轮覆盖跨设备投递。

〔观测〕`re/tools/server_cli_probe.py` 在独立 Xvfb 下点击 Linux 原版和复原端的 Battle → Create 与战役首关。四次均在请求的端口看到了本进程的 IPv6 监听和回环连接两端，进程退出后重新绑定成功。目录只用回环替身。端口冲突时两端的按钮与调用顺序见[§178](#178-开房失败后重试)，非零端口的客户端测试见[客户端](16-client.md#94-开房和战役端口)。

```bash
PY=.reference/venv/bin/python
$PY re/tools/server_lifetime_oracle.py --check
$PY re/tools/backend_lan_oracle.py --check
$PY re/tools/replay_player_oracle.py --check
$PY re/tools/server_cli_probe.py
cargo test --offline --lib graphwar_backend
cargo test --offline --test server_lifetime_truth --test backend_lan_truth --test server_loop_truth --test server_gsm_slice3_truth --test replay_player_truth
GODOT=.reference/godot/Godot_v4.7.2-stable_linux.x86_64
"$GODOT" --headless --path client --script res://tools/server_lifetime_check.gd -- --broadcast-port=0 --server-port=35245
```

〔观测〕按 §42 与 `9fe66fe` 逐行比较，表中除 `start` 外的七个入口和 §31 的剪辑点查询 `0x515140` 新增到全局实现表。两条原在胶水类，六条原在缺失类。13,263 个起点中 `implemented` 为 465 条，含 426 条 F1、37 个无项目行号入口和 2 个切段入口。S3 为 49 行，S4 为 88 行（39 个独立入口、49 个重复项）。有项目行号的 527 个函数及其中的 426 条 F1 均不变。

## 52. 准备页消息分帧

以下保留最初 24 步实验的条件和计数。现行探针还执行段位刷新并扩到 60 步，见 [§158](#158-准备页玩家行的四条刷新路径)。

〔观测〕`re/tools/setup_rows_oracle.py` 构造 Linux 原版客户端，按 24 个观察点单独供应消息。每条消息经原版 `0x5041b0 → 0x3e2830 → 0x3d3630`，每组之后执行准备页 `0x4d3180` 到 `0x4d449d`，在房主判断前截断。保留行哈希表、事件处理器、五槽循环和名字、外观查询。替代场景、贴图句柄、按钮注册及段位刷新。截断后归还尚未释放的两份引用和一次后端借用。未模拟玩家反馈当天的报文时序。

- `0x4d3acd → 0x3c2120` 查队伍，结果 2 从 `0x4d3ae4` 跳到下一个玩家。两张表分别在 `+0x170/+0x1a0`。原版实测新行和已存在的行均先更新士兵再更新名字。
- `0x4c1e40` 查 `PlayerNameLabel` 后再看名字表。空表 `0x4c1f3c`、未找到键 `0x4c1fca` 均跳到 `0x4c2047`，命中时 `0x4c2028` 调 `0x3ec130`，包括空字符串。
- `0x4c2ef0` 在 `0x4c33d7/0x4c3789/0x4c3b44` 先写各层可见性，在 `0x4c365f/0x4c3a16/0x4c3de6` 按实际命中写贴图，最后 `0x4c3f0c` 写反向的空槽可见性。

〔逐位〕`fixtures/setup_rows_truth.jsonl` 保存逐组消息、创建与释放顺序、传入标签的文字、五槽可见位、三层贴图键。探针在压缩记录前核对五槽写入次序和贴图一致性。`null` 表示未调用 setter。Rust 回归将同一组报文送入复原客户端，逐项核对记录和可见位。

〔观测〕`setup_rows_check.gd` 从回环 TCP 将 24 组消息送给实际客户端，等各组抵达后读取 `GameSetup` 节点。第三步主动在空标签中放入探测文字，下一次无名字更新必须保留它。后续检查真名、空名字、队伍迁移、机器人外观、未知贴图和编号复用。三种构建各通过 1,213 项。节点测试核对了可见性、资源名称和实例存活，不推断两端像素一致。

```bash
.reference/venv/bin/python re/tools/setup_rows_oracle.py --check
cargo test --offline --test setup_rows_truth --test setup_control_truth
GODOT=.reference/godot/Godot_v4.7.2-stable_linux.x86_64
"$GODOT" --headless --path client --script res://tools/setup_rows_check.gd
```

## 53. 客户端构造与名字事件的所有权

〔观测〕`re/tools/manager_constructor_oracle.py` 在断开连接、无玩家档案的条件下运行 Linux `0x517690` 和 Android `0x409c70`。时钟和散列键由探针提供。记录构造返回的 Rc、紧随其后的类型化 `add` 和表内 `Any` 的 vtable。存在独立 `get` 的类型再执行一次查询。Android 侧用 GNU `nm -nC` 读取未剥离的符号表。

- 〔逐位〕`fixtures/manager_constructor_truth.jsonl` 记录两端 22 槽的类型尺寸、三个句柄的偏移、按订阅 ID 排列的 69 组判别值与事件名、注册时的弱计数与借用字。回调地址按平台分列。第 3 槽就地构造，第 8 槽返回自 `Rc::new_cyclic_in`。其余 20 个构造入口在 Android 有具名的 `new`。
- 〔观测〕第 1、12 槽在 `new` 内注册，借用字为 0。第 8 槽无订阅。其余 19 槽的闭包均位于 `subscribe_to_events_event_handler` 下，注册时借用字为 -1。每个对象的原始弱计数从首次注册时的 3 逐条增加，包含隐含的 1。复原端使用 `Rc::weak_count`，不含隐含的 1。
- 〔观测〕Linux 另从两层订阅表取出实际闭包和数据指针，逐一执行到管理器入口。此步在目标方法首条指令截断，检查 `self`、强弱计数、独占借用与事件指针，返回后检查引用状态复原。55 次转交事件，14 次无参。每个 `linux.callbacks` 元素依次记录闭包、`WeakCaller`、目标方法、是否转交事件。转交指针不代表下游必读载荷。Android 只核验了闭包来源和存储结果，此步不推断 Android 方法体。
- 〔观测〕复原端从客户端类型容器实际取回 22 个对象，核对尺寸、释放后的借用状态、强弱引用、全局订阅顺序和下表初值。原版登记中的瞬时借用字以两端原版探针为准，未在复原端逐指令取样。

| 槽 | 构造 | Linux 调用点 → 入口 | Android 调用点 → 入口 | 核对项 |
|---:|---|---|---|---|
| 1 | `GraphwarTickHandler` | `0x517885 → 0x519690` | `0x409dec → 0x40b528` | tick 与累计时间为零，未暂停 |
| 14 | `GraphwarEffectManager` | `0x517cfa → 0x519ba0` | `0x40a33c → 0x40bc0c` | 空表，订阅 0 |
| 15 | `GraphwarModeManager` | `0x517d36 → [0x9bbcf0] → 0x5186c0` | `0x40a390 → 0x498090` | 模式字节 `01 03 00` |
| 19 | `FunctionHistoryRecorder` | `0x517e27 → 0x3f10a0` | `0x40a4e0 → 0x49d9a0` | 历史为空，订阅 35 |
| 20 | `GraphwarNameManager` | `0x517e63 → 0x519100` | `0x40a534 → 0x40af68` | 空表，订阅 5 和 14 |

〔逐位〕`fixtures/name_manager_truth.jsonl` 通过两端第 20 槽实际对象执行 15 步。`0x519350 / 0x40b190` 接收比内容多预留 17 字节的字符串。表内副本容量等于 UTF-8 字节数，队列 60 保留入参指针与完整容量。覆盖、相同值、空名、内嵌零和最大编号逐步核对。`0x518f10 / 0x40ad58` 重播时按本次运行的散列桶序复制，先核对顺序再按编号归一化。`0x519030 / 0x40ae74` 重复移除不发消息。原版步骤直接调用方法，复原端测试由共享队列触发重播与移除。外部报文到界面的分帧观察另见 §52。

```bash
.reference/venv/bin/python re/tools/game_client_oracle.py --check
.reference/venv/bin/python re/tools/manager_constructor_oracle.py --check
cargo test --offline --test game_client_truth --test graphwar_name_manager
```

〔观测〕按 §42 与 `66d2649` 逐行比较，上表五个入口各有独立 FDE。四个原在 `real-missing`，历史构造原在 `na:gdext-glue`。13,263 个起点中 `implemented` 为 470 个，含 426 条 F1、42 个无项目行号入口和 2 个切段入口。S3 差 49 行，S4 差 93 行，后者包括 44 个实现代表和 47 + 2 个重复分段。19 个订阅方法名由闭包路径获得，没有另算为独立入口。

## 54. 函数表与双端评分

〔观测〕沿 §53 的第 8 槽取两个原版客户端的 `GraphwarFunctionManager`。管理器 `+24` 持有共享函数表的句柄。锁内的表按 120 B 步长存储，键是士兵编号，`+8` 开始为 112 B 的值。下列方法都在这些实际对象上执行。

| 动作 | Linux | Android | 核对内容 |
|---|---|---|---|
| 写入文本、点列、激活 tick | `0x455e30 / 0x456810 / 0x456b80` | `0x488a9c / 0x489278 / 0x4895ec` | 重写、缺字段、空点列、多个编号 |
| 从表和管理器读函数 | `0x4558c0 / 0x455b60` | `0x488460 / 0x4887f4` | 缺键与空序列分开，非空时表内缓冲区和两个副本地址互异 |
| 透明度 | `0x455a40` | `0x4886a4` | 返回寄存器中 f64 的位型 |
| 可见、仍在揭示的编号 | `0x456df0 / 0x456f80` | `0x489858 / 0x4899f8` | 分别排序后核对两组 ID |

〔逐位〕`fixtures/function_data_truth.jsonl` 前 28 步共 146 次按 tick 取样。编号 210 在 100 激活，长度 214。107 仍在两组，108 起退出揭示组，167 透明度已是零但仍列为可见，168 退出可见组。另取 `30 × (tick − 100)` 发生 u32 回绕前后的 7 点。两端列表判断保留乘法回绕，淡出计算按长度整除 30，不随该乘法重新开始。

〔观测〕最后一步只运行 Android `0x4885d8`，把长度 1、容量 8 的函数移入已有条目。缓冲区地址和容量不变，两份文本、点列、两个 tick 全部清空。Linux 评分路径 `0x51a93d` 和管理器 `0x4561db` 都调用 `0x4413b0` 写表，不能把通用插表函数另算作该 setter。〔推断〕首字段的 24 B 与 `Vec<Token>` 同布局。参考解析、修正和评分之间的传递关系，复原端用 `MathFunction` 贯穿函数表、事件和评分。原字段拼写未知。

〔观测〕Linux `0x51eb90` 和 Android `0x415158` 都产生 96 B 进化器。构造器对函数、位置、生命两张表、回合、队伍取样时仅持有对应源锁。掩膜沿用传入的缓冲区。`0x51a750 / 0x411ddc` 评分后表内只有一个函数副本，五个可选项均为空。〔逐位〕复跑 §15 的 59 个评分局面及 12 个直接结算局面，两端结果序列和评分四字段均与原夹具相符。8 个评分局面穿障计数非零，含 `through` 的 2 和 `through_miss` 的 51。无有效命中时仍可返回非零计数。

〔观测〕结构审计复核 Linux `0x51acc8` 至 `0x51bcfc` 范围的 20 条指令，核对返回值 24 B 和种群元素 48 B 的写入偏移，同时检查 `graphwar_function_evolutionator::FunctionResult.function` 及 `MathFunction.tokens` 的类型。`fixtures/struct_audit.tsv` 的 80 项中 79 项匹配。〔未知〕剩余的 `ScoringContext` 是复原端的离线输入，原版评分调用点传进化器指针和分开的参数，无法据此证明有同型辅助结构。

```bash
.reference/venv/bin/python re/tools/function_data_oracle.py --check
.reference/venv/bin/python re/tools/evolutionator_oracle.py --check
.reference/venv/bin/python re/tools/score_truth.py --check
.reference/venv/bin/python re/tools/struct_audit.py tsv --check
cargo test --offline --test function_manager_truth --test evolutionator_truth --test evolution_search_truth --test remote_dispatch_truth
```

〔观测〕按 §42 与 `746409e` 逐行比较，仅 `0x4558c0` 与 `0x455a40` 从 `na:gdext-glue` 改为独立实现。正对照 `0x3c30c1 → [0x9bac98]` 通过。前者经槽 `0x9bacc0` 由 `0x3c2e1c` 等调用，后者经 `0x9bbd08` 由 `0x4b69fe` 调用。13,263 个起点中 `implemented` 为 472 个，含 426 条 F1、44 个无项目行号入口和 2 个切段入口。S3 差 49 行，S4 差 95 行，后者包括 46 个实现代表和 47 + 2 个重复分段。

## 55. 大厅控制器与房间来源

〔观测〕`re/tools/lobby_control_oracle.py` 从 Linux `0x3ef990` 和 Android `0x423de4` 构造大厅。仅在引擎边界替代节点查找、类型检查、借用、按钮写入和 `queue_free`。两枚按钮均预置一条订阅并填满容量。原版追加回调后取回新槽的闭包对象和 vtable，从表中的函数指针发起点击。

| 位置 | 双端观测 |
|---|---|
| `0x523c20 / 0x418d78` | 分配 120 B。头部 24 B 后的值含自身弱指针、16 B 的节点查找入参以及按 Local、Global、房间表排列的三个 24 B 句柄。句柄偏移依次为 24、48、72 |
| Linux `0x3f0090 / 0x3f0070`，Android `0x42443c / 0x424468` | 按钮订阅表从 +56 开始，+72 为长度。保留旧回调。构造结束强计数为 1，弱计数含隐含引用为 4。回调执行时为 2 和 5，独占借用字为 -1 |
| Local `0x3ef5f0 / 0x4237e0`，Global `0x3ef7c0 / 0x423ae0` | 两端都先写本地按钮，再写全球按钮，最后借用列表。Local 在 `0x3ef67b / 0x423880` 写 0，Global 在 `0x3ef84b / 0x423bc0` 写 1 |

〔逐位〕`fixtures/lobby_control_truth.jsonl` 从两种初值各执行构造和 7 次点击，共 16 步。两个平台用相同桶位，逐次比较按钮值、来源和行释放轨迹。来源变化后才移除旧行。保持来源时即使重复点击也没有释放调用。模拟强计数归零、仅余两条按钮弱引用时，再调两个闭包都没有引擎操作。〔观测〕离线测试用 `LanVBoxCore`，按输入编号排序比较释放集合。该测试无法证明场景中的行类型、逐次删除时点和控制器销毁顺序。真实控制器机器码的独立检查见 [§256](#256-大厅按钮订阅与房间行更新)。

〔观测〕开发版和 Linux、Windows x64 发布版（Wine）在本地目录与 Broker 上运行 `global_broker_check.gd`。重复点击 Global 保留行实例。通过探针直接改列表来源，控制器同步读取新值，旧行本帧进入释放队列，切回 Global 后新建行。〔推断〕复原端把查找入参表示为 `Gd<Node>`。`show_global` 可写属性是自建测试入口，未计作原版属性。缺节点时复原端允许测试场景跳过挂载。

```bash
.reference/venv/bin/python re/tools/lobby_control_oracle.py --check
.reference/venv/bin/python re/tools/weak_caller_oracle.py --check
cargo test --offline --test graphwar_lobby_control --test lobby_replay_control_truth --test weak_caller
.reference/godot/Godot_v4.7.2-stable_linux.x86_64 --headless --path client --script res://tools/global_broker_check.gd
```

〔观测〕按 §42 对照 `6da3df3`，只有两枚按钮的方法从 `na:gdext-glue` 改为独立实现。它们的行号锚属于绑定借用检查。13,263 个起点中 `implemented` 为 474 个，含 426 条 F1、46 个无项目行号入口和 2 个切段入口。S3 差 49 行，S4 差 97 行，后者包括 48 个实现代表和 47 + 2 个重复分段。

## 56. 安卓源码组归属与关卡预览表

### 56.1. 同名检索和类型复核

〔观测〕对 `707542b` 的 194 个 Android 入口按原来的 `src_fn_group` 归并，得到 132 组。用同一版源码复核旧 `ours_src`，102 组已指向同类型同名方法或自由函数，19 组能在同文件找到更准确的定义，10 组没有对应的本模块方法。余下 1 组 `Backtracer::install_panic_log_hook` 按 T110 保留安装代码标记。19 处改动纠正了台账的指向，不能据此判定原有程序行为有误。

〔观测〕`global_triage.py --denom-outside` 先跑 T105 对照与人工裁决，保留 `verdict` 的原判据，再按 Android 符号复核 `ours_src`。在模块映射文件里匹配定义所属类型、方法名及 trait 末段名，区分固有方法和自由函数。跳过没有函数体的声明、测试项、函数内的局部函数。无法解析、同组符号冲突、无匹配或有多处匹配都标为 `no-loc:review`，落点留空。这里只做词法检查，不能解析重导出、类型别名、所有条件编译分支或验证行为。

- `0x44486c` 对应 `EffectData::new`。旧落点是 `Vec2D::new`，新落点为生成粒子的固有方法。Linux 入口 `0x4ea690` 的证据见 `tests/effect_drawer_truth.rs`。
- `GraphwarFunctionInput::insert_text_at_caret` 和 `move_caret_end` 有同类型同名的 trait 转发方法。按原符号选择固有方法。反过来，`GraphwarButton::process` 对应 `IButton` 的实现。
- 在 `5fe1762` 补回关卡表的两个入口后，122 组方法包括 111 组固有方法、8 组 trait 方法和 3 组另有人工锚点的 `GraphwarEvent` 方法。另有 1 组自由函数、1 组分层锚点和 8 组待核查。`real-missing = 0/132` 只说明 T105 含人工裁决的检索均有命中。

〔未知〕在 `5fe1762`，以下 8 组尚未确认原版方法边界和实际调用是否一致。七组在同模块可见同名自由函数，绘制的一组另有桥接。均不直接判为缺实现。

| Android 入口 | 源码组 | 待查边界 |
|---|---|---|
| `0x3ab19c`、`0x3ab2bc` | `GraphwarRootNode` 的 `print_help_and_exit_if_requested`、`user_args` | 启动参数与退出路径，后续见 §60 |
| `0x3deec8`、`0x3df07c` | `GraphwarPlayScreenControl` 的 `append_debug_text`、`append_function_entry` | 面板写入与辅助函数，后续见 §58 |
| `0x43b400` | `AxisDrawer` 的 `IControl::draw` | `AxisDrawerCore` 与 `_scaffold/gdext_mod.rs` 里的节点回调，后续见 §57 |
| `0x450020` | `GraphwarPlayerScreenControl::update_buttons_background_in_vbox` | 自由函数与 `LivePlayerScreenControl` 的节点操作，后续见 §61 |
| `0x4afef0` | `GraphwarComputerPlayerManager::computer_function_thread` | 线程入口与计算循环，后续见 §62 |
| `0x4ca8b4` | `GraphwarCrashReporter::resolve_default_address` | 地址解析与调用者，后续见 §60 |

### 56.2. 关卡管理器的构造与查询

〔观测〕Linux `0x3a2977` 调 `0x4ad380`，`0x3a2af0..0x3a2b0f` 将返回的 48 字节写到根节点 `+0x1670`。`0x3b0eb9..0x3b0ec6` 取同一地址调用 `0x4a51c0`。Android 对应符号为 `GraphwarLevelManager::new`（`0x404760`）与 `get_level_data`（`0x3fc6d4`）。分别在两个 ELF 上执行，固定哈希种子，沿用模拟器的分配器和内存操作，保留原版插入和查表代码。

〔观测〕一次构造得到 `level_0` 至 `level_20` 共 21 项。逐键另分配输入后查询，双端均返回槽首加 `0x18`。先前把从槽尾减 `0x40` 误读为从槽首加 `0x10`。槽宽 `0x58`，故键占 24 字节，值占 64 字节。空串、缺数字、大小写不同、前导零、越界和末尾附加零字节的六次查询都返回空指针。〔推断〕以 `HashMap<String, LevelData>` 表达该布局和按内容匹配的语义，精确源码类型仍无法从 ABI 唯一确定。

〔逐位〕双端比较键、标题、描述原字节、回合上限判别字与有效载荷、模式四字节。跳过堆地址、`None` 时未使用的载荷与尾部填充。`fixtures/level_manager_truth.jsonl` 仅以长度和 CRC32 记录描述，Rust 回归按这两项核对描述。`level_10` 的预览上限仍为 4，实战上限仍为 6。

〔观测〕按 §42 核对，与 `707542b` 相比只有 `0x4a51c0..0x4a5384` 和 `0x4ad380..0x4af54a` 的两个入口由区域推断改为 `entry:no-loc`。全局 476 个实现入口含 426 条 F1、48 个无位置入口及 2 个拆段入口。区域推断剩 191 条，邻居传播 193 条、字符串线索 39 条，合计 423 条候选。两侧地址不重复计入 F1。关卡开局分派 `0x499740` 不在本次变更范围。

```bash
.reference/venv/bin/python re/tools/level_manager_oracle.py --check
.reference/venv/bin/python re/tools/global_triage.py --denom-outside --check-ledger
.reference/venv/bin/python re/tools/test_denom_owners.py
python3 re/tools/function_coverage.py --stats
python3 re/tools/check_status.py
cargo test --offline --test denom_rest_p4 --test campaign_control_truth --test campaign_data
bash client/run.sh selftest
```

## 57. 四份坐标轴实现

〔观测〕`AxisDrawer` 的 `IControl::draw` 在 Linux 为 `0x4e05b0..0x4e0c18`，Android 为 `0x43b400`，macOS x86_64 和 arm64 分别为 `0x128650`、`0x16ab6c`。后两者取自[双架构库](19-android.md#6-itchio-发行包与-macos-符号)的具名符号。`re/tools/axis_drawer_oracle.py` 用 Unicorn 分别执行四份机器码，在绑定层接管借用、转换和释放，注入控件尺寸，记录画布操作。未启动 macOS 应用。

〔逐位〕四份代码对 [8 组输入](../fixtures/axis_drawer_truth.jsonl) 的变换、矩形和线段序列一致，逐个比较坐标、宽度、颜色的 f32 位串及布尔标志。在 `1702 × 914` 下，常规档 `0/1/2/3` 依次画 `0/2/20/102` 条线。额外注入的字节 `4/255` 均画 20 条，未发现游戏提供这两档设置。另测第一档主轴的小数尺寸 `781.25 × 612.5` 和关闭网格的零尺寸。后者纵向缩放为负零，`0.0 - unit` 在此会得到正零，已改成 `-unit`。

〔观测〕节点从 `_scaffold/gdext_mod.rs` 移到 `axis_drawer.rs`，与 Rust 对拍共用逐条发出图元的路径。`client/tools/plane_on_screen_check.gd` 通过棋盘切换六种输入并跨帧观察实际回调中的画线次数。计数测试用于检查接线，未验证 GPU 光栅化。

〔观测〕对照 `5fe1762`，仅 `0x4e05b0` 从 `na:gdext-glue` 改为 `entry:no-loc`。全局 477 个实现入口含 426 条 F1、49 个无位置入口及 2 个拆段入口。§56 的 Android 待查项由 8 组降到 7 组。其余 123 组同类型方法包括 111 组固有方法、9 组 trait 方法、3 组人工锚点。另有 1 组自由函数和 1 组分层锚点。

```bash
.reference/venv/bin/python re/tools/axis_drawer_oracle.py --check
cargo test --offline --test axis_drawer
.reference/godot/Godot_v4.7.2-stable_linux.x86_64 --headless --path client --script res://tools/plane_on_screen_check.gd
```

## 58. 函数面板和回放截图

### 58.1. 富文本

〔观测〕对照 [macOS 双架构符号](19-android.md#6-itchio-发行包与-macos-符号)和 Android 具名入口，Linux 直接调用者分别落在根节点的帧循环和对局控制器的帧循环。

| `GraphwarPlayScreenControl` 方法 | Linux ELF | Android ELF | macOS Intel / Apple Silicon |
|---|---|---|---|
| `clear_state` | `0x3d8fd0` | `0x3deb08` | `0x95b00` / `0xbdfe0` |
| `append_debug_text` | `0x3d93c0` | `0x3deec8` | `0x95ef0` / `0xbe3a0` |
| `append_function_entry` | `0x3d9590` | `0x3df07c` | `0x960c0` / `0xbe554` |

〔逐位〕对两个追加入口分别执行 Linux 和 Android 机器码，保留原版 Rust 字符串构造、分配和替换。7 组样本在 Godot 边界的调用序列、颜色位串、字号及 UTF-8 文本一致。调试文字从控制器 `+0x38` 取标签，压入四项后弹出三项。函数记录的两个调用点 `0x3dd7b3` 和 `0x3ddaef` 直接传标签，压入和弹出各四项。原版的清空方法在 Linux 截图路径 `0x3a5f4e` 执行，末尾跳到槽 `0x9ba908`。

〔逐位〕[T113 预注册](../fixtures/denom_rest2_plan.txt) 第 2.4 项只在运算符前插入零宽空格的判据被证伪。每组 8 字节由 1 字节匹配项和 7 字节替换项组成。Linux `0x3e7195` 和 Android `0x3ed430` 都按 7 字节推进。`+` 的替换项为 `e2 80 8b 2b e2 80 8b`。七种符号两侧各有一个 U+200B，相邻符号间有两个。此操作只改变显示文本。回放 `1793897298` 在 tick 700、1490 间往返时，自测直接比对实际富文本，保留零宽空格。

### 58.2. 截图和日志

〔观测〕`re/tools/media_capture_oracle.py` 在 Linux 固定时钟，接管 Godot 和文件系统调用。执行 `GraphwarRootNode::process` 从 `0x3a5760` 到 `0x3a619c` 之前的截图和提示清除分支，保留原始 `PlayScreen` 表查找、目录选择、格式化、日志入队、清空与追加。独立执行权限回调 `0x3b4ec0` 和目录方法 `0x3b00d0`。平台名称和保存结果是注入参数。

〔逐位〕[9 组样本](../fixtures/media_capture_truth.jsonl) 记录权限允许和拒绝、目录分支、截图成功、两种写入错误及缺少屏幕时的操作、文字和期限。原先推断为路径缓存的 `+0x16b0` 收到带时间戳的日志。`0x1a602c` 与 `0x1a559e` 分别提供日志前缀和消息，后者紧邻的 `graphwar_remote_event_handler.rs:417` 属于下一段格式串。返回目录没有时间戳。桌面截图路径为 `<系统图片目录>/Graphwar/graphwar_<Unix 秒>.png`。成功显示完整路径，写入错误显示 `Error saving image ` 和 Godot 错误名。满 3 秒时不清空，多 1 纳秒才清空。

〔观测〕在隔离的 XDG 目录用 Xvfb 和 Godot 4.7.2 驱动真实回放按钮。捕获时隐藏回放控件，生成可重新加载的 PNG，尺寸与视口一致，随后恢复控件。无头模式未取得图像时只检查收尾。〔未知〕移动端媒体库发布、本机权限弹窗和不同系统的实际目录映射仍需真机复测。

〔观测〕相对 `0981494`，三个 Linux 面板入口均从 `na:gdext-glue` 改为 `entry:no-loc`。全局 480 个实现入口包括 426 条 F1、52 个无位置入口和 2 个拆段入口。Android 新确认两组固有方法，同类型方法共 125 组，待核查 5 组。其余 1 组自由函数、1 组分层锚点。两个追加方法的运行证据见 [play_text_truth.jsonl](../fixtures/play_text_truth.jsonl)。

```bash
.reference/venv/bin/python re/tools/play_text_oracle.py --check
.reference/venv/bin/python re/tools/media_capture_oracle.py --check
cargo test --offline --test play_text_truth --test media_capture_truth
bash client/tools/media_capture_check.sh
```

## 59. 回放视频和剪辑检查点

### 59.1. 从按钮到文件

〔观测〕[回放按钮记录](../fixtures/replay_capture_truth.jsonl) 覆盖 Linux `0x3b0830` 和 `0x3a5760`。在 Godot、编码器、控制器和事件注入处记录调用，分别给定客户端时钟与播放器游标。时间比较、剪辑点查找、路径、日志、错误文本和到期时间由原版执行。

| 步骤 | `save_clip` | `save_summary` |
|---|---|---|
| 建立 | `0x3b1b20` 传 false。隐藏控制栏，重绘，临时静音并暂停。`0x3b1cc0` 经 `0x9baa68` 调 `0x515140` 取严格晚于当前 tick 的剪辑点 | `0x3b398f` 置捕获和等待一帧，申请权限。`0x3b3c08` 传 true。回首个普通检查点、清场、隐藏控制栏、重绘。`0x3b3da7` 取最后一个剪辑点 |
| 取图 | 写入器存在时每帧取一次，`0x3a68ad` 调 `add_frame`。不等权限位 | 每次先等一帧，若仍在等待权限则延后取图。`0x3a648f` 调 `add_frame` |
| 未到终点 | `0x3a6a06` 从游标下一条注入到 `player.tick + 1` | `0x3a65d0` 前往下一个普通检查点，重设一帧等待 |
| 已到或越过 | `0x3a7748` 写文件，日志行 1096，解除临时静音。保持暂停 | `0x3a84fb` 写文件，日志行 1022，清除摘要与捕获标志 |

两边均先收图，再比较 `GraphwarTickHandler` 的 tick 和 `+0x16fc`。普通片段在末尾找不到更晚剪辑点时释放写入器、恢复控件并解除临时静音，不保存文件。摘要表为空时 `0x3b404f..0x3b4094` 丢弃写入器，面板存在时恢复按钮并清摘要位，倒计数仍在。缺面板和后续帧另见 §351–352。文件名为 `graphwar_<Unix 秒>.mp4`，沿用 §58 的目录。成功和失败均恢复控件，显示结果至严格超过三秒。

### 59.2. 图像、编码和 MP4

〔逐位〕[写入器记录](../fixtures/video_writer_truth.jsonl) 来自 Linux `0x4f0bb0 / 0x4f0e20 / 0x4f0610`，包括库内 OpenH264 和 minimp4。限制单核，模拟时钟、同步、诊断格式化和 Godot 文件边界。用 `(37i + 11 + 17k) mod 256` 填充第 k 张图的第 i 个字节。11 组包括混合格式、奇数宽高、空输入、小图编码失败、不支持的格式、打开和写入错误。只入库尺寸、时序、错误名和摘要值。

- RGB8 与 RGBA8 的原始值为 4 与 5。奇数宽度在每行右侧补零像素，奇数高度在底部补零行。OpenH264 复用一张 YUV420 缓冲，累积 Annex-B 字节。
- 普通片段每张图调用一次编码器，步长 16,666,667 ns。`Timestamp + Duration` 每步取整毫秒，前三次输入为 0、16、32。摘要每张图重复编码 30 次，每次成功加 500 ms。失败不写入、不推进时间戳。4×4 样本输入一次后时钟仍为零。
- `Graphwar Clip` 传给 `init_video`。两种模式均以 60 fps 封装，摘要的 30 次编码对应半秒成片。编码时钟与 MP4 播放时长分开。空码流仍生成 156 字节容器。`FileAccess` 用 WRITE 模式，原版依次读文件错误和打开错误。

〔逐位〕本机 Linux x86_64 与 Wine 下的 Windows x64 测试程序用同一组合成图，逐字节比较 11 份 H.264 流和 10 份交给文件接口的 MP4，全部相同。打开失败那组没有 MP4 缓冲传给 Godot。前者还核对了补零数据和 YUV 的长度或 CRC32。〔未知〕不同 CPU 路径、其他图像或平台的编码字节。真实视口验证另见[客户端回放视频导出](16-client.md#97-回放视频导出)。

### 59.3. 四版 macOS 对照

〔逐位〕重跑 §31 的 Linux / Android 对照。另用 [macOS 四版](19-android.md#71-版本差异) 的原版代码分别建表，用与 Android 一致的 80 字节记录投影，只保留所读字段。代替向量扩容与 libc 内存复制，保留原排序、去重和查询。每个切片在冻结的 401 份回放、103,183 条输入上均与 [replay_player_truth.jsonl](../fixtures/replay_player_truth.jsonl) 的 2,754 个普通检查点、1,591 个剪辑点和 5,568 次查询一致。

| macOS | `GraphwarReplayPlayer::new` x86_64 / arm64 | `get_next_clip_checkpoint` x86_64 / arm64 | 查询归属 |
|---|---|---|---|
| 2.0.53 | `0x7ed20 / 0x9491c` | `0x7eac0 / 0x9464c` | 播放器 |
| 2.0.54 | `0xd41b0 / 0xb0a14` | `0xd3f50 / 0xb0744` | 播放器 |
| 2.0.57 | `0x181860 / 0x1105c0` | `0x445f0 / 0x449d0` | 后端，另查空槽 |
| 2.0.60 | `0x50180 / 0xf2d3c` | `0x30e70 / 0x149398` | 后端，另查空槽 |

〔观测〕Linux `0x3d6d70..0x3d7263` 有独立 FDE 和直接执行记录，Android 同名入口 `0x3d9878`。相对 `7787ca4` 将这一条从 `unknown` 改为 `entry:no-loc`。实现入口 481 个，含 426 条 F1、53 个无位置入口和 2 个拆段入口。`real-missing` 候选仍为 423 条。旧版同名方法不参与目标版计数。

### 59.4. 复核

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
export GW2_VIDEO_DUMP="$(mktemp -d)"
cargo test --offline --lib graphwar_video_writer
cargo test --offline --test graphwar_video_writer --test media_capture_truth
.reference/venv/bin/python re/tools/video_writer_oracle.py --check --compare "$GW2_VIDEO_DUMP"
.reference/venv/bin/python re/tools/replay_capture_oracle.py --check
.reference/venv/bin/python re/tools/replay_player_oracle.py --check
.reference/venv/bin/python re/tools/macos_replay_oracle.py --history
```

不加 `--history` 时仅核对目标库。只跑编码器机器码时可省去 `--compare` 和输出目录。窗口测试须先部署带 `gdext-bindings` 的客户端库。

## 60. 启动参数与崩溃报告

### 60.1. 两次解析

〔观测〕Linux 2.0.60 的扩展初始化在 `0x420f3e` 或 `0x420f75` 调 `0x3b5290`。它先调用 `0x3b5390` 提取参数（见[§214](#214-进程参数与用户参数的两次收集)），再调 `0x3aab20`。对应 Android `0x3ab19c`、`0x3ab2bc` 的两个根节点方法。macOS x86_64 / arm64 的同名符号分别位于 `0x120f10 / 0x165060`、`0x120ff0 / 0x16515c`。旧版符号的缺失只用于定位版本差异。

〔逐位〕[原版执行样本](../fixtures/root_args_truth.jsonl)包含 23 组。写入合成 argc 和 argv 后，在 `0x3b52bb` 读到帮助的错误字节 `0x0c`，版本为 `0x0e`。两者通过 `(kind | 2) == 14` 的判定，输出后 `fflush(NULL)` 并 `_exit(0)`。原版 Linux 和复原端在管道捕获、禁用颜色时，扣除 godot-rust 初始化行，长短帮助的 881 字节及长短版本的 18 字节分别相同。命令行版本为 `Graphwar II 0.1.0`。另在 Wine 中用 itch.io Windows 包的 `Graphwar.exe` 和搭载复原 DLL 的 Windows Godot 执行 `--headless -- --help` 及 `--headless -- --version`。去除初始化行后，两个长选项在 Linux 与 Windows 的四份输出分别逐字节相同。Windows 目标的两个样本测试也在 Wine 通过，系统错误消息按宿主系统处理。未在原生 Windows 控制台验证。

〔观测〕其他错误在第一次解析时释放。第二次从 `0x3a2396` 运行到 `0x3a27c6`，在创建日志服务前记录参数和格式化错误正文。解析失败时 `0x3a24af..0x3a24d3` 清除两个地址和本机服务端口，恢复广播端口 42968 和日志端口 46868。解析成功后 `0x3a2564` 和 `0x3a26af` 各自解析完整地址。命令行中的首尾空白不剔除。五个下划线别名与长名指向同一字段。实测该路径只为颜色控制读取了环境变量。`LOGGER_PORT` 和 `CRASH_REPORT_ADDRESS` 出现在帮助占位符里，不能据此当成环境变量接口。

| Linux 实机启动方式 | Battle 后首个请求 | UDP 端口 |
|---|---|---|
| 分隔符后使用空格、等号或下划线别名，三组 | 显式回环 Broker，首帧均为 2.0.60 的 VersionInfo | 自选 |
| 参数放在分隔符之前 | 回环代理收到目录站点的 CONNECT | 42968 |
| 广播端口重复，长名和别名各一次 | 回环代理收到 CONNECT | 42968 |
| 地址无效，广播端口有效 | 回环代理收到 CONNECT | 自选 |

〔观测〕以上六组先检查主菜单未绑定，再按 Battle，退出后重新绑定同一端口。两端一致。代理不转发，未请求官服房间列表。使用方式和未接入的服务见[客户端说明](16-client.md#98-启动参数)。

### 60.2. 日志内容与目标地址

〔观测〕[23 组原版执行](../fixtures/crash_report_truth.jsonl)从 `0x4c5fa0` 进入。Godot 文件、路径、时钟、线程创建、HTTP、TCP 和文件写入由内存桩提供。`0x4c60ae` 关闭文件，`0x4c60bc` 只用去空白后的长度判空。`0x4c6199..0x4c61ef` 交给线程的是原始正文、绝对路径和显式地址。取出这份捕获数据，单独执行工作线程入口 `0x438220`（`0x43af5b` 经槽 `0x9bb918` 调用）。没有读取、清空或上传玩家的崩溃日志。

- 〔观测〕`0x43822f` 检查显式地址，有值时原样使用。缺少时才调用 `0x4c6520` 请求目录。`0x4c6759..0x4c6764` 去首尾空白并解析完整 SocketAddr。单独 IP、域名、非法端口都失败。`0x4c6825..0x4c6880` 只保留 IP，将端口设为 42972。目录返回 `[fe80::c%3]:9191` 时结果为 `[fe80::c]:42972`。显式 IPv6 地址保留作用域和端口。
- 〔观测〕`0x438380..0x43838a` 设置连接超时 10 秒。`0x4384b9` 把原文交给 write_all。只有成功才在 `0x438628` 调用 `0x4c5e60`，写入零字节清空。Linux 模拟 EACCES 时，错误按 Debug 格式显示。清空失败消息的首个占位符来自 `0x4c5e9b` 读到的路径。时间只在日志前缀中。旧版推断的两次时间、裸 IP 自动补端口和独立环境变量优先级均已移除。
- 〔未知〕真实服务端对上传的处理、实际线程调度、其他系统本地化的系统错误正文。本节复跑注入的 I/O。生产路径和默认值差异见[§236](#236-崩溃报告的启动与发送)。

### 60.3. 入口核算与复核

〔观测〕相对 `89ee717`，两条根节点入口来自邻居传播，`resolve_default_address` 来自字符串线索，`clear_report` 来自未知，`send_pending_report` 先前仅按库内行号归为 `na:std-mono`。五个完整 FDE 与 Android 方法分别对应，未增加 527 分母内的 F1。Linux 全局表计 486 个实现入口，含 426 条 F1、58 个无位置入口和 2 个拆段入口。候选 420 条，区域和传播各 191 条，字符串 38 条。Android 无项目行号源码组中，116 组固有方法、9 组 trait 方法、3 组类型锚点，另有自由函数和分层锚点各 1 组，剩余 2 组待核查。线程闭包不另算同名方法。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
.reference/venv/bin/python re/tools/root_args_oracle.py --check
.reference/venv/bin/python re/tools/crash_report_oracle.py --check
.reference/venv/bin/python re/tools/broker_address_oracle.py --check
cargo test --offline --test root_args_truth --test crash_report_truth
# 部署 gdext-bindings 客户端后，需 Xvfb、ImageMagick 和 xdotool
.reference/venv/bin/python re/tools/broker_cli_probe.py
```

## 61. 玩家页商品网格

### 61.1. 从商品表到按钮回调

〔观测〕[原版执行器](../tools/player_grid_oracle.py)从 Linux ELF 的 `load_items`（`0x4f57d0`）进入，保留三张表的哈希与查找、节点递归与类型判断、插入行、订阅记录、`WeakCaller` 和档案 setter 的机器码。替身提供 Godot 对象、场景、贴图、文件保存边界和终止 panic 的出口。[样本](../fixtures/player_grid_truth.jsonl)中，三类贴图表各有一个合成加载器槽，档案保存态是黄色，预览态是红色。

| 分组 | Linux 名字表 | 数量 | 场景加载调用点 | 插入调用点 | 订阅记录的入口 | 传给 `0x3d10e0` 的函数 |
|---|---|---:|---|---|---|---|
| 皮肤 | `0x9606b0` | 15 | 裸按钮分配 `0x4f596b` | `0x4f5d1b` | `0x4f7770` | `0x4f7940` |
| 脸 | `0x960538` | 15 | `0x4f5ff5` | `0x4f6359` | `0x4f57a0` | `0x4f7870` |
| 帽子 | `0x960930` | 27 | `0x4f66bb` | `0x4f6a20` | `0x4f8c10` | `0x4f77a0` |

〔观测〕57 个按钮各持有一个订阅。读取 `Vec` 中的闭包指针和虚表，再调用实际注册的函数。把档案 `+0xac` 固定为 0 时，三次点击只写预览。单独将这位设为 1 后，每次调用只更新对应的保存字段，另外两个字段保留旧值，进入 `save` 的次数均为 1。此处没有执行购买过程。最后把控制器强计数设为 0，旧订阅不再修改档案。保存函数内的文件操作另由 `re/tools/player_config_oracle.py` 核对。

〔观测〕`0x4f7bb0..0x4f804d` 对应 Android `0x44fa48`。首行已有两个控件、次行为空时，再放七个按钮，先补首行再填次行。第 5 个按钮先挂进新行，随后才把行挂到父容器。`0x4f8330..0x4f8768` 对应 Android `0x450020`。从每个条目的子节点开始递归匹配 `SkinBackgroundButton`，跳过类型不符的同名节点但继续进入它的子树。条目自身和同一条目中第二个有效匹配都不写。刷新缺一张皮肤底图会早退，加载商品遇到缺失贴图则走 `unwrap`。逐项删除必需资源与控件的失败顺序见 [玩家页商品加载与刷新](16-client.md#99-玩家页商品加载与刷新)。

### 61.2. Mac 交叉核对与计数

〔逐位〕[静态检查](../tools/macos_grid_check.py)只取 `load_items` 中指令引用的表。macOS 2.0.60 的 x86_64 表地址分别为 `0x765ef0`、`0x765d60`、`0x766170`，arm64 为 `0x70e740`、`0x70e5c8`、`0x70e9c0`。四版共八个架构切片中，三个分组的 57 个 UTF-8 键、长度及次序逐一等于 Linux 执行记录。〔观测〕各切片的具名 `load_items` 依次有三处直接调用插入助手和一处刷新，刷新又有两处直接调用底图助手。此处未执行 Mac 界面。

〔观测〕相对 `39a2db1`，两条 Linux FDE 从 `na:gdext-glue` 转入 `entry:no-loc`，全局表 488 个实现入口由 426 条 F1、60 个无项目行号入口和 2 个拆段入口构成。420 条候选未变。Android 的 132 组中，117 组固有方法、9 组 trait 方法、3 组类型锚点，另有自由函数、分层锚点和待核查项各 1 组。`load_skins` 等三个分组方法的边界依 Android 闭包名和 Linux 内联块推断，未计作三个新增独立入口。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
.reference/venv/bin/python re/tools/player_grid_oracle.py --check
.reference/venv/bin/python re/tools/macos_grid_check.py --history
.reference/venv/bin/python re/tools/player_config_oracle.py --check
cargo test --offline --test player_screen_cutover_truth
```

## 62. 机器人计算线程与结果交付

〔观测〕`re/tools/worker_delivery_oracle.py` 在 Linux 原版的 `TurnInfo` 回调创建通道后留住 136 B 参数块。使用固定单调钟和随机流，在同一个模拟线程执行 `0x438780 → 0x47a300`，完成搜索、通道交付和两次事件泵。构造器 `0x51eb90` 与 `0x47a393` 分支读取同一个函数模式。对拍中模拟线程与建档共用 TLS，名称先消耗一个 u64，不能据此断定原生线程使用相同的随机流或完成时刻。

| 模式 | 原版调用点 | 搜索入口 | 旧种群处理 |
|---|---|---|---|
| 普通 | `0x47a41e` | `0x51b440` | 移入代循环，收到每槽个体数 |
| 微分方程 | `0x47a3d3` | `0x51d080` | `0x51d10c` 查射手函数，`0x51e650..0x51e6ac` 在返回前释放传入的旧种群 |

〔逐位〕用 [30 个搜索输入](../fixtures/evolution_search_truth.jsonl)重跑，按位比较发送到通道的 132 个个体的有效 token、常数与评分字段。评分过程的 1,252 次调用另有专门比较，沿用原有的 CPU 对照处理一处 Unicorn 的 NaN 符号差别。新增[交付记录](../fixtures/worker_delivery_truth.jsonl)继续检查 Tick 收到的首个体和发布的函数文本。复原端经真实 `TurnInfo` 捕获参数块后，测试替换一次发送端来比对整份种群，原样转到管理器的接收端。第一个 Tick 先发布更新（34），再提交（32），第二个 Tick 无重复请求。

〔观测〕另四组在工作线程开始前先移除实体，复原端这四组直接使用原通道。移除玩家 7 时，两种搜索都照常完成。`0x47a436` 尝试发送一次，`0x47a43b` 取回未送达的向量，随后释放各个已分配的 token 缓冲区和向量本体，两次 Tick 均无请求。移除士兵 101 时仍可送达。此处只向管理器发布 `EntityRemoved`，没有同时删除位置等测试输入。

〔观测〕Mac 2.0.60 两个具名入口为 x86_64 `0x1920f0`、arm64 `0x9649c`。四版八个架构切片分别运行两种模式和两种穿障碍标志的笛卡尔积。`re/tools/macos_worker_check.py` 跳过构造器内体，记录参数并停在实际选择的搜索入口。32 次均将两个编号、代数、精英数和旧种群传入搜索，只有普通模式额外传每槽个体数。以上范围不含 Mac 搜索体或运行时线程调度。

〔观测〕相对 `f9ceeac`，Linux `0x47a300..0x47a512` 从区域候选移至独立实现入口。全局 489 个实现入口由 426 条 F1、61 条无项目行号入口与 2 个拆段入口构成。419 条候选含区域 190、邻居传播 191、字符串 38。Android `0x4afef0` 现对应 `GraphwarComputerPlayerManager::computer_function_thread`，无项目行号的 132 组分为 118 组固有方法、9 组 trait 方法、3 组类型锚点、1 组自由函数和 1 组分层锚点。归属核查到此覆盖 §56 表内八个待查组，行为证据各自限于所列样本。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
.reference/venv/bin/python re/tools/computer_player_oracle.py --check
.reference/venv/bin/python re/tools/evolution_search_oracle.py --check
.reference/venv/bin/python re/tools/worker_delivery_oracle.py --check
.reference/venv/bin/python re/tools/macos_worker_check.py --history
cargo test --offline --test evolution_search_truth --test computer_player_truth
```

## 63. 关卡开场和普通对局的生成回调

### 63.1. 从实参区分两个闭包

〔观测〕在 Linux 原版上对连接 89 走 `0x499740` 的 21 个有效键，抵达 `0x466d20` 时读返回地址、两组数据指针和 vtable。`rdx+32` 指向地形回调，`r8+32` 指向布局回调。逐个解引用捕获的栈槽，对照服务器模块注册表与士兵的所有者。这个探针在交接点截断生成器，完整开场及单次验收由[原有驱动](#25-战役开场与布局验收)分别执行。普通对局另用两连接的 `-skip` 投票进入 `0x474490`，保留原生成器执行到两次释放。

〔观测〕Android 的 `bl 0x3dc29c`、macOS 的 `generate_level_custom` 直接调用点按实参寄存器找到 vtable，读取大小和调用槽，与各自符号表核对。macOS 的 `{closure#0}` 是地形，`{closure#1}` 是布局。四版双架构共 8 个切片各有 22 个调用点，33 个不同回调入口。当前 [44 行交接记录](../fixtures/campaign_callbacks.tsv)只收 2.0.60，各地址属于所在列的二进制。`captures` 为 Linux 捕获内容，其他构建只比捕获字节数、符号、槽位、共用关系及散布下限。没有在 macOS 上运行整局。

| 布局回调（内部关号） | Linux 捕获 | 作用 |
|---|---|---|
| 0、1、16 | 靶子、士兵、位置三张表 | 首靶与首名士兵的斜率 |
| 2、4、7、12 | 上述三表和模块容器 | 直线阻挡，12 只检查阻挡 |
| 3 | 无 | 直接返回真，通用放置检查仍执行 |
| 6、8、10、13、17 | 上述三表和模块容器 | 多靶有向可达性 |
| 5、9、11、14、15、18、19、20 | 士兵表、模块容器、人和机器人的玩家 ID | 分组后检查可达性 |
| 普通对局 | 另行克隆的容器弱引用所在栈槽 | 跨队可达性及人数相等时的队内平衡 |

〔观测〕21 关的 42 次传参对应 10 个地形入口和 21 个布局入口。散布下限 15、5、10、6 分别有 2、4、8、1 个调用方，共用的四段各有 24 B FDE。32 B 是相邻起点间距。`0x49f360` 的 FDE 只有 3 B。已按原 ELF 改正 [开场表](../fixtures/level_setup_anchors.tsv) 的这两类范围。普通对局用另一对闭包，`0x466c20` 在克隆弱引用前另检查空弱指针。

〔观测〕Linux `0x47483d/0x474844` 取 `0x957f80/0x957fa8` 后直接在 `0x474856` 调用生成器。两块 8 B 的捕获数据在 `0x467229`、`0x467251` 按布局、地形的顺序释放。`0x47485b` 才取回先前克隆的弱引用。Android `0x4aa914 → 0x3db780` 及 macOS 2.0.53/54 各保留一层 `generate_level`，2.0.57/60 在 `setup_and_start_game` 内直接传两个闭包。〔推断〕复原用 `Box<dyn FnMut>` 表达所有权和调用槽，保留显式随机字流。共用的几何与路径辅助方法按重复代码抽取，未据此断定作者的源码写法。

### 63.2. 台账口径与复算

〔观测〕以 `3f226eb` 为对照。527 表内关卡的 26 个有行号回调中，18 个 v2 名称保持不变，8 个旧 `hyb:*` 名称按回调实参消歧。`0x49e880`、`0x4a5e80`、`0x4a91b0`、`0x4a93e0` 也在 C-08 的历史冲突表中。尤其 `0x4a8d30` 传入 `0x4a93e0` 和 `0x4a91b0`，后者是 `setup_level_16` 的布局回调，先前落到同形的 `setup_level_0`。保留原始 `boundary_audit.tsv`、排除表和双轴预测，M7 在叠加前检查原输入。8 条地址指认转为具名父方法指认，`pin=addr` 的 F1 从 70 降至 62，F1 总数仍为 426。按方法去重仍有 30 个共享落点，关卡占 17 个、35 条 F1。

〔观测〕表外 5 个关卡闭包和普通对局的 `0x466c20` 在传播后归入 `L6-callback / na:other / closure-in-fn`，不另计独立手写方法。三个区域候选和三个未知起点由此有了归属。全局实现入口仍为 489，候选 416（区域 187、邻居 191、字符串 38）。`--no-entries` 差集为 118 行，含原有 112 行和 6 个闭包。`--no-manual` 仍相差 49 行。控制测试会拒绝错关号、错角色、错调用点和错误的共享关系。

```bash
PY=.reference/venv/bin/python
$PY re/tools/campaign_callbacks.py --check --history
$PY re/tools/campaign_open_oracle.py --check
$PY re/tools/state_callbacks_oracle.py --check
$PY re/tools/level_generator_oracle.py --check
$PY re/tools/global_triage.py --self-check
$PY re/tools/test_global_triage.py
python3 re/tools/test_batch4_accounting.py
cargo test --offline --lib graphwar_level
cargo test --offline --test level_generation_flow_truth --test campaign_open_truth --test campaign_cycle_truth
```

## 64. 实体移除与死亡排期

### 64.1. 原版房间和离线输入

〔观测〕`re/tools/removal_oracle.py` 在 Linux 2.0.60 原版房间中运行事件派发和结算。玩家 70 的士兵 71 从 (−4, 0) 提交 `0`。对方玩家 73 的士兵 75 位于 (0, 0)，半径 0.5。原版在采样下标 374 命中，在执行窗口发出 `LifeQueuedDeath` 和特效，预定 tick 为 172。随后向原版依次投递 101 至 173 的时钟事件。

| 改变的输入 | 原版输出 |
|---|---|
| 结算前一次或两次移除 75 | 不命中 75，无对应排期、特效和死亡通知 |
| 移除未放置的 72 或两次移除 `u32::MAX` | 仍命中 75 |
| 对所有者 73 设置 `bot_0` | 74 和 75 登记 `AshEffect`，改为普通皮肤也保留已有登记 |
| 直接对士兵 75 设置同一皮肤 | 仍为 `DeathEffect` |
| 执行窗口已经发出排期和灰烬特效，随后两次移除 75 | 原排期和特效已经发出，tick 172 无死亡通知 |
| 75 的纵坐标改为 0.35 | 半径 0.25 时未命中，0.5 时命中下标为 389 |

〔逐位〕`fixtures/removal_truth.jsonl` 的前 12 组测试分别从初始化与批间输入两种入口运行。对照命中下标、排期、激活时间、特效类型、坐标位型、开始时间以及实际死亡通知。特效的会话分配 ID 不在比较范围内。原版结果由机器码生成，复原代码不读取预期的特效或死亡作为输入。另两组固定位置，只改变生命表，见 §138。

〔观测〕原版 Linux `0x4556d0 → 0x444fd0` 清理士兵归属，`0x454420` 清理生命表和待处理死亡。离线工具按文件顺序处理已有的 `EntityRemoved`，不额外生成一份级联。首批后只投影模式、归属、皮肤和移除，不回填 `LifeInfo`、`EntityEffectInfo`、`DestroyObstacle`。各轴按计算窗口推进到执行截止 tick，再在下一批前应用新输入。窗口内取消待处理死亡的时序有独立原版房间对照，三轴的 `killed` 指标仍保留原先的统计位置。

### 64.2. 冻结回放的独立核对

〔观测〕2026-12-15，以上一提交 `244795b` 为对照。401 份回放有 286 份进入结算，282 份有发射。1088 个执行窗口中有 8 个空批，其余 1080 批共 1290 发。快照还含两个清单文件。三轴各有 7 批变化，无已命中批次退回。未改比较字段、分母选择或冻结语料。

| 驱动与口径 | 内容 | 种类和顺序 | 延迟死亡 | 挖洞点 |
|---|---|---|---|---|
| `fire/default` | 647→652 / 1080 | 1075→1080 / 1080 | 366/385→368/380 | 207/294 |
| `batch/default` | 647→652 / 1080 | 1075→1080 / 1080 | 366/385→368/380 | 207/294 |
| `batch_conv/batch/strict` | 647→652 / 1080 | 1075→1080 / 1080 | 347/385→348/380 | 207/294 |

〔观测〕先移除、后结算的五批没有剩余死亡对照对象，故该项分母减少 5。另两批各排除一名误判，仍有其他字段差异。下表批号从 0 起算。

| 回放 / 批 | 已移除实体 | 移除 tick | 进入计算 tick | 结果 |
|---|---|---|---|---|
| 1782647078 / 0 | 374025 | 53639 | 61542 | 仍有字段差异 |
| 1782673653 / 1 | 401171 | 24565 | 24719 | 内容命中 |
| 1782675099 / 0 | 183504 | 12481 | 15560 | 内容命中 |
| 1782675586 / 0 | 184743 | 19422 | 19697 | 仍有字段差异 |
| 1782927404 / 1 | 83231、83138 | 37812 | 37987 | 内容命中 |
| 1782928065 / 1 | 83465 | 77420 | 77901 | 内容命中 |
| 1787655342 / 1 | 102145 | 35811 | 35934 | 内容命中 |

〔观测〕`re/tools/removal_replays.py` 按执行窗口内原版死亡类特效坐标的两个 f64 位型查找唯一的在场实体，并以特效开始时间与三轴 `queued_deaths` 分别核对。遇到多解、无解、重复排期或时间差都报错。457 条普通死亡、363 条灰烬、54 条火花，共 874 个实体和 tick 在三轴均吻合。计算起点仍取回放的 `FunctionActive.active_tick − 60`，本检查只验证相对于该起点的排期。

- 856 个实体的首条 `LifeInfo{alive:false}` 恰落在预定 tick。另有 342 条重复死亡通知。
- 2 批有 3 个实体提前被移除，10 批有 15 个预定时刻晚于记录尾。后者实际是否死亡未知。逐条见 `fixtures/removal_replays.tsv`。
- `fire` 和 `batch` 的 `killed` 取排期 ID，`batch_conv` 沿用逐发命中 ID。收敛层另有 20 批共 106 次重复命中，同一个实体仍只发一次排期。保留三条旧口径，可与历史护栏直接对照。

〔观测〕按 `fire` 的失败字段优先级，`Y` 189 批、`E1` 129 批、`X` 92 批、`C` 14 批、`E2` 4 批。这里的 428 批与延迟段分开统计。`diffconv_parity` 的两条内部路径在 1290 发的点序列、停止位置、阻挡、命中和修正文本上逐位相同，349 个排队挖洞点和 1290 个爆炸点一致。该检查不证明与原版一致。

按[状态页 §3](00-status.md)生成三轴 JSONL，核对冻结指纹、分数和死亡排期。额外的原版探针和内部一致性检查如下。

```bash
R=.reference/replays/gw2-replays-snapshot/replays
for p in removal life_team soldier_manager turn_manager; do .reference/venv/bin/python "tools/${p}_oracle.py" --check || exit 1; done
cargo test --offline --test replay_removal_truth --test graphwar_game_state_manager
cargo run --release --offline -q --example diffconv_parity -- --dir "$R"
cargo run --release --offline -q --example replay_diff -- --dir "$R" --quiet
```

## 65. 房间终点与录像终点

### 65.1. 原版的发送、接收和录制

〔观测〕Linux 2.0.60 房间在 `0x470eb0 → 0x3c2bc0 → 0x456810` 发布轨迹，`0x472470` 结算爆炸。`re/tools/recording_endpoint_oracle.py` 用两个独立原版实例，保留发送端 `0x504500` 产出的修正函数、端点和爆炸三个包，在已配置队伍与模式的接收端走脚本化套接字。接收端 `0x5041b0` 解码，`0x3e2830 → 0x3c2530` 重算曲线，按方向保留起止横坐标之间的点，再由 `0x456810` 以保留的末点发事件。录像订阅 `0x3d4fa0` 看到后者。爆炸坐标只经历解码。

〔逐位〕从 (−0.75, 0) 输入 `0`，发送的 `end_x` 与爆炸 `pos_x` 同为 `24.993749999997554`，接收后都为 `24.99374999999755`。这个微小差异足以裁掉最末一点。录像 `end_x` 为 `24.984374999997556`，爆炸仍在解码后的坐标。16 个样本覆盖双向、障碍、微分方程、空输入与奇点。Rust 从请求建房，对照三包字节、接收与录制事件，及原版 `0x3d5740` 写出的 4,876 字节 gzip。见 `fixtures/recording_endpoints.jsonl`。

〔观测〕冻结语料有 1,291 条 `FunctionPoints`，其中 `1782762445` 截至同步阶段，未进入执行。其余 1,290 发按批内顺序配对爆炸，240 发的横坐标与记录末点不同，涉及 226 批，含 162 个单发批。95 批的差异不超过 `1e-9`，131 批更大。〔逐位〕用**已知**爆炸横坐标、起点和修正文本作为接收端输入，保留录制时的 f64 位型，原版重算 8,065,413 点，1,290 个末点横坐标全部与记录一致。该项是事后接收端对照。§28 研究的是再读一遍录像时的舍入。

### 65.2. 前向对拍与出生坐标的多解

〔观测〕`replay_attrib --drive fire --policy default --recording` 仍用 §64 的回放输入、执行时基、投影与逐字段比较器。新增分数只处理预测得到的 `FunctionInfo / FunctionPoints / EffectInfo`，其他报文原样通过。用完整窗口的射手顺序、提交文本、模式和激活时间，不把观测到的修正值、末点、爆炸坐标或后续伤亡回填。`--max-diffs` 只限制报告明细，设为 0 也检查后续消息块。

| 输出层次 | 内容命中 / 1080 | 输入与处理 |
|---|---:|---|
| 原始 `fire/default` | 652 | 房间输出，三轴护栏不变 |
| `decoded` | 784 | 加一次真实网络解码 |
| `recorded` | 923 | 再经复原客户端和录像订阅，逐批隔离 |
| `placement` | 1010 | 在上一行基础上，仅替换能从开局唯一反推的坐标分量 |

〔推断〕Linux `0x465b4b` 的生成式取 `t=k/2^53`，`abs(x)=23t+1`、`y=(t+t)×14−14`。从开局 `PosInfo` 逆算中心，在 ±32 个整数内正算并按收包位型过滤。原版编解码器独立扩大到 ±128，按不同 f64 计数。1,088 发两轴各有一个候选，179 发仅横轴有两个，13 发仅纵轴有两个，10 发两轴都有两个。平局或无解的分量保留观测值。仅计射手的两轴都唯一的批次，命中 888/889。候选范围不证明隐藏随机种子，也不适用于任意自定义摆位。独立输入和支持数实验见[§165](#165-在结算之前预测录像字段)。

〔观测〕`placement_envelope` 将全部实体的候选笛卡尔积逐一用于整局，保留批间状态，超过 4,096 套会报错。282 局共 2,745 套、37,421 次发射模拟。226 局所有候选都吻合，280 局至少一套能解释整局。按批分别为 959 和 1,078。这里用实测结果筛选，**不能计为前向预测命中**。详见 `fixtures/recording_corpus.json`。原版同一接收坐标对应两个服务端起点的反例见[函数攻略 §7](guide/02-函数与弹道.md)。

### 65.3. 数学库对照与复跑

〔逐位〕本机 glibc 2.44 下仅 `1783428287 / 2` 与 `1783428358 / 0` 无相容候选。对这两发微分方程，`re/tools/recording_math.py` 把相同原版 ELF 分别绑定到 Steam Runtime sniper 的 libm 2.31 和本机数学库。前者从开局候选与已提交文本采样至边界，后者按解码后的终点重算。两发的爆炸坐标和录像末点均逐位吻合。首发样例前者产出 4,078 点，后者保留 4,079 点。统一换为 2.31 会改变另外三批，前向 `placement` 为 1,008/1,080，相容 1,076/1,080。五例均为独立采样对照，无障碍和房间时序。〔未知〕各局实际数学库、出生随机数与录制平台无法从这些对照唯一确定，不按结果切换实现。

`P` 为仓库虚拟环境，`D` 选本地输出目录。可选的旧数学库只用于两个离线进程和独立的原版实例。本次本机 `libm.so.6` SHA-256 为 `3f8e6b51b408826f4c48e537e5fd5fe955bfc3a78905516994de0d8ff14f9ff9`，跨主机需复核。沿用 [AGENTS.md §3](../../AGENTS.md) 的 Cargo 环境。

```bash
P=$PWD/.reference/venv/bin/python
R=.reference/replays/gw2-replays-snapshot/replays
D=$(mktemp -d)
"$P" re/tools/recording_endpoint_oracle.py --check
GW2_ORACLE_PYTHON="$P" cargo test --offline --test room_cycle_truth calculated_points_through_receive_and_recording -- --nocapture
cargo build --release --offline --example replay_attrib --example placement_envelope
B=$CARGO_TARGET_DIR/release/examples
"$B/replay_attrib" --dir "$R" --drive fire --policy default --recording --json "$D/p"
"$B/placement_envelope" --dir "$R" --json "$D/e" --jobs 8
"$P" re/tools/recording_corpus.py --json "$D/p" --envelope "$D/e" --check
M=$PWD/.reference/steam/sniper-3.0.20261110.268881/x86_64-linux-gnu/libm-2.31.so
echo "5461e535328078fb72f25f7ca2bf36bc71c415bbf573ccdfa289a7b796ddfdd3  $M" | sha256sum -c || exit 1
LD_PRELOAD="$M" "$B/replay_attrib" --dir "$R" --drive fire --policy default --recording --json "$D/p231"
LD_PRELOAD="$M" "$B/placement_envelope" --dir "$R" --json "$D/e231" --jobs 8
"$P" re/tools/recording_math.py --libm231 "$M" --json "$D/p231" --envelope "$D/e231" --check
```

### 65.4. 五发录像换用 Android ARM64 数学库

〔观测〕沿用 §65.3 预先选定的五发和全部六组开局候选。`re/tools/waydroid_libm.py --replays --check` 用 Android 2.0.60 解析原提交文本、以 0.01 步长运行 `0x3b5374` 到边界。开局候选用 Linux 原版编解码求得。点数组末点通过同一个 Linux 编解码器交给 Linux 接收端，并分别比对爆炸坐标和录像横坐标。实验保留独立采样条件，没有模拟整场碰撞，也没有按已知结果剔除候选。

〔逐位〕共用宿主函数的 Android 控制组与本机原生 Linux 客户端的六条完整点数组相同。换用[指定的 ARM64 libm](19-android.md#44-waydroid-的-arm64-数学库样本) 后，所有点数和横坐标不变。`1783266262 / 0` 的 16,063 点中有 15,769 个纵坐标不同，最大绝对差约 2.47×10⁻¹³，爆炸纵坐标不再吻合。`1783428287 / 2` 只变了三个中间纵坐标，末点不变。`1783428358 / 0` 的两个候选都没变化。后两发仍找不到同时匹配爆炸坐标和录像末点的候选。原始数字见[六组明细](../fixtures/waydroid_replays.json)。〔未知〕录像的实际平台与数学库，C-13 仍开放。

## 66. 准备页请求与按钮闭包入口

### 66.1. 从注册表区分闭包和消费入口

〔观测〕Linux 2.0.60 的准备页、根节点和两种按钮管理器共注册 18 种闭包。`re/tools/button_callbacks.py` 从原版对象读取已装入的虚表，确认注册者的指令引用该表、两个槽都指向独立 FDE。Android 按闭包符号、内联行号和父方法里的表引用复核。macOS 两个切片同时检查 `+24` 的 `FnOnce::call_once` 适配入口和 `+32` 的具名闭包体、闭包序号与捕获大小。逐项地址在 [button_callbacks.tsv](../fixtures/button_callbacks.tsv)，每列只对该构建有效。加 `--history` 时另查三个旧版的六个切片，不将旧版地址写到表内。

| 原版源码归属 | Linux 引用表的入口 | 闭包数 | Linux 捕获大小，按源码顺序 |
|---|---|---:|---|
| `GraphwarRootNode::ready` | `0x3a2e10` | 4 | 8、8、16、8 B |
| `ButtonManager::new` | 内联于 `0x3a2e10` | 1 | 8 B |
| `FunctionButtonManager::new` | `0x3f0270` | 1 | 8 B |
| `GraphwarSetupControl::ready` | `0x4cf670` | 8 | 8、8、8、8、8、56、24、96 B |
| `GraphwarSetupControl::connect_entry_buttons` | `0x4c4c20` | 4 | 各 16 B |

〔观测〕两个聊天按钮各自注册同一类闭包，另有两种后端订阅。它们的普通入口 `0x4d1f10 / 0x4d2f70 / 0x4d2600` 以前按旁注落在三个接收方法，现在按 R2 归回 `ready`。`LockButton` 的 `0x95f338+24` 指向 `0x4d88b0`，`+32` 指向 `0x4d1e00`。普通入口可反复点击，消费入口另归还一次捕获的后端引用。按钮管理器的注册和命令次序见 `re/tools/function_button_oracle.py`。本表不证明每个回调的行为和内存布局已完全等价。

〔观测〕18 个闭包体和 13 个含项目行号的消费入口保留在 527 表，归父方法指认。加上四个带行号的注册者共 35 条 F1。另有三个表外消费入口 `0x3b6e90 / 0x4008a0 / 0x4d9470` 在全局表标作 `L6-once`，其中后两个原属邻居传播候选。`0x4d97d0 / 0x4d90e0` 有独立 FDE，未列入 13,263 个 Ghidra 起点。受此修订影响，F1 仍为 426，按行去重从 316 变为 313。闭包表达式与编译器生成的消费入口不应重复计算手写实现。

### 66.2. 准备页请求

〔观测〕`re/tools/setup_request_oracle.py` 保留 Linux 原版注册、客户端构造和替换、事件循环与序列化。以替身提供 Godot 句柄和文本输入，`LockInfo` 和 `NewConnection` 经 `0x5041b0 → 0x3e2830 → 0x3d3630` 设置状态。调用已安装的按钮入口及 `on_text_change`（`0x4c27f0`）、`on_chat_submitted`（`0x4c44b0`）后，在下次事件循环前读取队列。没有打开网络连接。

〔逐位〕三种节点组合各八步，逐项比较原版和复原端新增请求的顺序、编号、序列化字节。四个模式按钮只发 tag 18–21。行按钮按换队、移除玩家、增加士兵、减少士兵注册，分别发 11、12、16、17，携带原玩家号的 32 位，含 `0xffffffff`。锁按钮取当前 `lock` 的反值发 68，点击不直接改写状态。房名写入后端，有客户端时发送一次 22。聊天仅在连接处理器的已连接标记置位时发送 70，保留空串、空白和连接号 0。旧客户端销毁后仍使用同一组回调，新请求进入新队列。

〔观测〕普通设置按钮缺失时略过该项。四个行按钮分别缺失时，原版进入 `graphwar_setup_control.rs` 的 `260:145 / 267:149 / 274:145 / 281:151` 解包失败分支。〔观测〕客户端第 190 至 218 行每隔四行一次的队列借用与 Windows COFF 中八个具名请求方法相符，后端另有一组同类方法，见 §107。〔未知〕原始可见性。

```bash
PY=.reference/venv/bin/python
$PY re/tools/button_callbacks.py --history --check
for name in setup_request setup_rows setup_control entry_change_team function_button; do
    $PY "tools/${name}_oracle.py" --check
done
$PY re/tools/test_global_triage.py
cargo test --offline --test setup_control_truth --test entry_change_team --test graphwar_game_client
```

## 67. 从输入闭包到客户端请求

〔观测〕沿用 §66 已定位的注册槽。`re/tools/input_delivery_oracle.py` 从原版 Linux `ready` 取编辑、回车、函数键盘的三个虚表，分别调用 +24 和 +32 的入口。每个环境只放一份后端引用。探针以原版构造器另建带 22 个模块的客户端，重绑这个引用，再走真实远端事件分派写入连接 18、回合模式、玩家及回合。电脑表只填查询用的键，不启动线程。未注入士兵、生命或伤害事件。这里借回放入口取得客户端，未启动套接字。

〔观测〕162 次调用中 14 次编辑时无客户端，后端仍缓存原文。另 53 次编辑进入 `0x516ad0 → 0x463340`。60 次提交进入 `0x514a10 → 0x516510 → 0x516ad0`，然后两次到达 `0x463340`。其余 35 次只经过按钮入口。更新和提交均检查本地编号表（`0x516c42 / 0x516669`）和电脑表，追加一条即离开循环（`0x516e09 / 0x5167b8`）。因此同一个客户端的两个本地玩家同时行动时，顺序会影响选人。未检查生命表。固定同一名本地回合玩家并注入全部八种 `GameStateInfo`，再强制调用编辑和提交，各态均追加 34、34、32。这里强制触发了回调。真实编辑状态和接收端对重复提交的处理另见[§69](#69-准备后的编辑与计算边界)。

〔逐位〕`fixtures/input_delivery.jsonl` 记录原版每次调用后的缓存及新增请求，共 73 条更新（34）、38 条提交（32）、7 条开始（31）。包含空串、空格、换行、π、内嵌零字节和最大 u32 编号。顺序回合、无本地玩家、清空士兵等固定样本按每一步对照缓存、请求顺序、标签和序列化字节。同时回合让原版跑出三人表的全部六种遍历序，各试四种电脑组合。Rust 测试按本次实际遍历序选相应原版行对拍，独立检查六行的选人，未强制两端采用同一哈希种子。场景接线见[编辑与提交的生效时机](16-client.md#101-编辑与提交的生效时机)。

```bash
PY=.reference/venv/bin/python
$PY re/tools/button_callbacks.py --history --check
$PY re/tools/function_button_oracle.py --check
$PY re/tools/input_delivery_oracle.py --check
cargo test --offline --test input_delivery_truth --test function_button_truth
python3 re/tools/function_button_live.py
bash client/run.sh selftest
```

## 68. 按类型读取模块和请求添加电脑玩家

〔观测〕Linux 客户端 `0x516450 / 0x5164b0` 从 +0x40 取容器，分别在 `0x516473 / 0x5164d3` 调用 `0x46aa50 / 0x46aea0`。两者共享 `152:22` 的借用和 `152:49` 的解包位置。第一条从根节点 `0x3b1c93` 取时钟用于片段终点，第二条从 `0x3a707a / 0x3b3f6c` 取录像器用于保存。macOS 2.0.60 的 Intel 和 ARM 切片保留完整名 `GraphwarGameClient::get_module::<GraphwarTickHandler>`（`0x86d20 / 0xb2bbc`）及 `::<GraphwarGameRecorder>`（`0x86d90 / 0xb2c34`）。复原端合并为一个泛型方法，去掉原先按值取走测试替身的两个方法。

〔观测〕`re/tools/module_container_oracle.py` 先用登记的入口在 Linux 和 Android 执行原版模块容器。`re/tools/macos_module_check.py` 独立按 Mac 符号选入口，提供有空位的表和未到末次释放的引用。四个版本、各两个架构分别核对 25 个添加与替换、23 个直接查找和 20 个弱引用查找。包含缺项、错误类型、过期及空弱引用。按模块名对齐后，虚表反推的值大小、替换时旧对象强计数减一和命中时强计数加一均与两版 ELF 一致。Linux 和 Mac 的两个客户端外层入口再验证指针身份，容器已有 0 或 2 个共享借用时均归还到调用前的值。这里没有执行引用计数归零的析构。Mac 历史版本只提供各自样本。

〔推断〕Linux 归属表里 `get_module_wk` 的 20 个入口对应一个源码方法，客户端两个 `get_module` 入口对应另一个方法。依据是各实例共享的源码位置、具名类型实参和原版对象行为。编译前的泛型参数名和可见性未知。Linux 的旧混合匹配来源仍留在表中，新的核对记录见 `fixtures/impl_mismatch.tsv`。

〔逐位〕`re/tools/add_bot_oracle.py` 从 Linux 六处调用读出等级 3、10、25、100、250、1000，另试 0 和最大 u32。给连接处理器与本地玩家表分别设置不同编号和连接标记。在 64 组输入中，Linux `0x516970`、Android `0x408e7c` 和四版 Mac 的八个切片对是否入队及 16 个有效字节一致。只认连接处理器（Linux `0x5169aa → 0x46b180`），包括已连接且编号为 0 的情况。给队列预留一条记录在末槽，新记录从头部环绕写入。复原端逐项比较 tag 9、两字段的位型和 Linux 原版序列化字节。只测试 0/1 连接标志。非菜单等级不代表服务器支持的难度。

```bash
PY=.reference/venv/bin/python
$PY re/tools/module_container_oracle.py --check
$PY re/tools/macos_module_check.py --history
$PY re/tools/add_bot_oracle.py --history --check
cargo test --offline --lib f3_landing_tests
cargo test --offline --test graphwar_game_client --test game_client_truth
```

## 69. 准备后的编辑与计算边界

〔观测〕`re/tools/input_room_live.gd` 给两个主场景各开一个本机 TCP 房间，走直接加入、设置、等待输入。两端在独立数据目录运行，原版用 Linux 2.0.60 的 PCK 和库，运行时均为 Godot 4.7.2。房间按脚本发事件，保留根节点和输入框每帧处理。物理键用 `Window.push_input`，屏幕按钮直接发信号，队伍变化后主动调 `force_update_cb`。检查了 [30 组界面状态](../fixtures/input_room_live.jsonl)，包括焦点、编辑状态、原文和偏移标签。〔逐位〕同一操作窗口内 28 条更新或提交请求的 UTF-8 JSON 载荷与次序相同。未比较 TCP 分段、握手顺序或发包耗时。输入框查表顺序见[客户端的输入目标与修正常数](16-client.md#102-输入目标与修正常数)。

〔观测〕`re/tools/input_room_oracle.py` 取上述首组的原版 JSON，交给原版 `0x5041b0` 解码，再由 `0x3dee00` 分派给 §37 的更新和提交入口。连接 11 的士兵 71 位于 (−4, 0)，连接 12 的士兵 74 位于 (4, 0)。同时行动时第二人输入 `x-x` 并提交的时机按行变化。每行取两个不同的士兵遍历顺序，另测一个顺序回合。每局只调用一次 `0x3c2bc0`。

| 第二人提交前的最后一个操作 | 士兵 71 进入计算的原文 |
|---|---|
| 输入 `x` 并回车 | `x` |
| 再回车进入编辑，补 `/2`，未再次提交 | `x/2` |
| 重新提交 | `x/2` |
| 用屏幕键盘再补 `+1` | `x/2+1` |
| 按下并松开屏幕发射键 | `x/2+1` |

〔观测〕首次提交把 71 从待提交表移除，原版仍按当前回合表接受文本更新。重复提交没有第二条 `FunctionFire`。顺序回合由第一人直接触发计算。进入同步和执行后分别重发相同的三条请求，两阶段都没有新事件，抽查的房间字段未变。复原端按自身遍历序选择相应[原版记录](../fixtures/input_room_truth.jsonl)，比较到下一回合的事件、待提交项、确认名单、计时、点列和地形摘要。11 条原版记录共 284 步。未测接近截止时的公网延迟。

〔观测〕冻结的 401 份回放有 1,302 条 `FunctionFire`，其中 355 条在 `SimultaneousTurns`。剔除已进入计算才出现的 6 条和没有后续计算文本的 11 条，338 条能按同回合、同士兵配对。62 条在准备后仍有 `FunctionInfo`，其中 13 条至少变过一次，2 条改回原文，11 条最终不同（10 份回放，含 1 条清空）。338 条的计算原文都等于等待阶段最后一条 `function`，未用 `corrected_function` 替代。例见[零基事件索引](../fixtures/input_room_replays.tsv)首行，回放 `1782642582` 的第 112 号事件为准备，115 号清空，119 号计算原文为空。回放不提供实际按键或修改者的意图。

```bash
unshare --user --map-root-user --net sh -c 'ip link set lo up && python3 re/tools/input_room_live.py --check'
.reference/venv/bin/python re/tools/input_room_oracle.py --check
python3 re/tools/input_room_replays.py --snapshot .reference/replays/gw2-replays-snapshot/replays --check
cargo test --offline --test room_cycle_truth --test plane_drawers_slice2_truth
```

## 70. 弱引用回调的类型与生命周期

〔观测〕从原版构造器、事件注册表和控件订阅记录取出 62 个不同的 Linux 闭包入口。给每个闭包传入强引用数为零的对象，跟到复制弱引用后调用的代码，确认 23 个 `call` 和 16 个 `call_0` 各自对应的注册者。每个入口恰有一个「方法、接收类型」组合。对象分配大小单独比对，大小相同不用于定名。见[逐项地址表](../fixtures/weak_specializations.tsv)。

〔观测〕Mach-O 的 Rust v0 路径把类型参数放在方法上。`WeakCaller::call_0::<T>` 只有接收类型，`WeakCaller::call::<T, A>` 的 `A` 为 `&GraphwarEvent`，玩家档案页的特例为 `&str`。Mac 的地址按[切片](19-android.md#6-itchio-发行包与-macos-符号)分别记录，短横线表示未找到独立实例。按同一类型和方法交叉执行的结果如下。

| 原版 | x86_64 独立入口 | arm64 独立入口 | 与 Linux 同键的数量，依次为 x86_64 和 arm64 |
|---|---:|---:|---:|
| macOS 2.0.53 | 39 | 39 | 39 / 39 |
| macOS 2.0.54 | 37 | 35 | 37 / 35 |
| macOS 2.0.57 | 26 | 26 | 25 / 25 |
| macOS 2.0.60 | 26 | 24 | 25 / 23 |

〔观测〕八个切片合计 252 个独立入口，每个执行 §10.2 的六种状态。跨平台同键的借用冲突位置、释放参数、转发字、非零写入和返回时计数一致。2.0.57 和 2.0.60 额外出现 `GraphwarGameRecorder`，Linux 在 `0x3d4fa0` 内联。Android 的[35 份记录](../fixtures/android_weak_truth.jsonl)也逐例执行六种状态。其旧式符号只明示方法，未按大小补写类型。表中 `rc_bytes` 包含计数和借用位，Android 的 `size` 是代码符号大小。

〔观测〕有效对象从强、弱和借用计数 `1/3/0` 进入，替身回调中为 `2/3/−1`，返回为 `1/2/0`。无参、事件引用和字符串切片分别转发零、一、两个机器字。对局页的特例在实例内直接把对象 `+139` 置 1，另经[真实事件泵](16-client.md#103-对局页的函数事件订阅)复验。借用冲突指向 `src/weak_caller.rs` 的 `11:28` 和 `17:28`。

〔推断〕据此恢复两个静态泛型方法，按值接收 `Weak<RefCell<T>>` 和普通函数指针。可见性、原始类型别名与参数拼写未知。复原端的事件引用在 §108 统一为 `&GraphwarEvent`，网络观测、服务端适配器和关卡读取器仍会携带额外上下文。这里验证的是原版实例的归属与所列分支，未证明复原端生成相同的所有单态化入口或完整对象布局。

```bash
.reference/venv/bin/python re/tools/weak_caller_oracle.py --check
.reference/venv/bin/python re/tools/play_subscription_oracle.py --check
.reference/venv/bin/python re/tools/weak_specializations.py --history --check
cargo test --offline --test weak_caller --test play_screen_slice1_truth
```

## 71. 房间列表的构造与点击入口

### 71.1 构造与按帧投影

〔观测〕Linux `0x420ff6` 经 `0x9bb740` 调用 `0x4f8e80`。执行这个构造器及 Android `0x450a90`、macOS x86-64 `0x15b4d0` 和 arm64 `0x136110` 的 `IVBoxContainer::init`，传入可辨识的 Godot 基类和已初始化的随机数种子。四个结果均为 112 字节。`+0 / +16` 的发送端与接收端指向同一通道，`+32` 保留 24 字节基类，`+56` 是空表，`+104` 为假。Mac 侧替换分配和复制调用。复原库在 64 位 release 构建检查上述位置，debug 下 gdext 的基类多占 8 字节。

〔逐位〕Linux 在新建通道上运行 `0x3f4970 / 0x3fba00`，IPv4 与 IPv6 各有一条 32 字节载荷原样收回。空通道返回的前三字节是 `02 00 00`，最后一个发送端经 `0x403400` 释放后是 `02 00 01`。`process` 检查前两字节，遇到这两种错误都会结束排空。

〔观测〕[原版列表执行器](../tools/room_list_oracle.py)控制场景节点、引擎调用、贴图句柄、借用边界和最终连接入口，实际运行 Linux `0x4f90b0` 的两个源表分支、分配订阅闭包、发送和接收、更新行表以及清理路径。17 帧记录包含以下区别。

- 同键改变标题、人数、模式和锁状态时复用原行和订阅。人数两侧各有两个空格，含 `4294967295`。`0x4f9d52` 取的禁用位与事件 62 的 `GameInfo.locked`（`+0x3e`）一致。四张贴图表中各模式的索引通过不同句柄核查，未比较贴图像素。
- 处理器消失时原行仍在。有处理器、空目录时进入清理并释放旧行。两者也区别于用户切换来源时的显式清理，见[验证 §55](#55-大厅控制器与房间来源)。
- 点击按行键重查 LAN，未命中再查 Broker。显示 Global 时，同键 LAN 记录仍优先。投递当前查得的地址，可能与建行时不同。点击后隐藏列表，下次 `process` 仍会在可见性判断前调用 `0x5159a0`。同一地址连续投递两次，观测到两次进入该函数。最终网络连接的存续不在此探针范围。

### 71.2 回调、地址和历史版本

〔观测〕两条更新分支引用 `0x9601e8 / 0x960210`，闭包环境均为 56 字节。虚表 `+32` 的 `0x4f01c0` 保留发送端和后端引用，`+24` 的 `0x500070` 消耗两者。两者与 Android `0x449124` 的查表次序、投递结果见 [16 例查找](../fixtures/room_lookup_truth.jsonl)和[入口对照](../fixtures/room_entries.jsonl)。人为把记录的地址标签写为 2 时没有投递。直接用两端事件解码器喂 `null`、空串或缺字段均失败，IPv4、IPv6 成功。此内存试验不能推出协议字段可选。

〔观测〕Mac 四版双架构的具名回调各跑 16 例。2.0.53 和 2.0.54 直接进入 `start_client_to_remote_server`，2.0.57 和 2.0.60 先投递。Intel 旧版符号保留 LAN 的 `Map<Iter<SocketAddr, LanGameInfoInt>, _>`，其他切片保留 Broker 的 `Iter<SocketAddr, GameInfo>`。这是每个切片能独立定位的实例，单一符号名不能限定点击只查一张表。〔未知〕原作者使用 `entry` 的具体表达式及早期 `get_join_address` 方法在目标版是否仍以内联形式存在。

### 71.3 切片终点与注册代码

〔观测〕两个真正的 Join 入口遇到借用冲突时把 `0x9600b0` 作为 `graphwar_lan_vbox.rs:59:40` 传入错误路径。另两个历史匹配项用它表示切片结束位置。跟踪实际读取，只访问 `0x9600a0` 和 `0x9600a8` 处的指针与长度，对应参数 `text`。`0x5005b0` 注册 `PlayerShowcase.on_text_change`，`0x500810` 注册 `GraphwarFunctionInput` 的四个方法，其中两个调用 `0x4dec00` 构造元数据。逐个调用十个普通与指针调用入口以确认接收类型。两处旧匹配的计数范围见 [C-23](CONFLICTS.md)。

### 71.4 根节点回到准备页

〔观测〕[准备页探针](../tools/setup_chat_oracle.py)运行 Linux 原版 `ready`，在 `process_button_pressed` 的三个片段替换节点查找返回值和绑定操作，从查找处执行到释放绑定之前。`0x3b2312 / 0x3b2c3a` 查找后通过 `0x4c5e10` 操作缓存的 `ChatButtonPlay`，传入 0 和 1，分别写禁用和启用。Android `0x4ca2f4` 也有同样极性。缺按钮时均不写。第三处 `0x3b2f06` 取贴图加载器并调 `0x4c1ae0`，依次清聊天框、复位两枚现存图标并隐藏弹窗。缺对局聊天按钮时跳过对应图标。独立核查递归查找与复原库 29 个方法和类型组合，不能由符号存在推出全部调用路径等价。

复跑使用本地参考库。Rust 列表测试核对无引擎宿主，真实节点及回环检查见[客户端房间列表检查](16-client.md#104-房间列表与加入时序)。

```bash
P=.reference/venv/bin/python
for t in room_init room_lookup room_list lan_entry lobby_control setup_chat; do
    "$P" "tools/${t}_oracle.py" --check
done
"$P" re/tools/macos_room_check.py --history
"$P" re/tools/graphwar_nodes_oracle.py --check --library client/libgw2_rebuild.so
cargo test --offline --test lan_broker_live_truth --test setup_control_truth
cargo test --release --offline --features gdext-bindings --lib room_list_object_matches_the_live_offsets
```

## 72. 绘制事件与共享源码落点

### 72.1 订阅时序

〔观测〕[绘制事件表](../fixtures/drawer_callbacks.tsv)记录六张虚表。Linux 执行真实注册代码，替代 Godot 运行时的句柄和引用操作。逐表调用 `+32` 的可复用入口和 `+24` 的消费入口。Android 与四版 Mac 双架构按父方法、局部引用次序、捕获大小和具名闭包交叉检查。跨平台静态核对只覆盖这些关系。

| Linux 父入口 | 事件与虚表 | 复用 / 消费 | 对照结果 |
|---|---|---|---|
| `0x4b7a70` | 增加 `0x95e558`、销毁 `0x95e580` | `0x4b8210 / 0x4d8e30` | 两个独立的 24 B 捕获，均追加局部矩形 |
| 同上 | 清空 `0x95e5a8` | `0x4b8010 / 0x4d94f0` | 以全图矩形替换已有更新 |
| `0x4e25b0` | 特效 `0x95fb50` | `0x4e2d50 / 0x500470` | 读事件 44 的 `+24` 编号，先后加入 17 和 18 |
| 同上 | 时钟 `0x95fb78` | `0x4e2a30 / 0x4fffb0` | 进入时钟回调，待处理编号保持不变 |
| `0x515320` | 后端代理 `0x961fa8` | `0x5153f0 / 0x520100` | 16 B 捕获，按编号取当前处理器，未命中时跳过，消费入口另释放一次强引用 |

〔观测〕棋盘在 `0x4b7cb1 / 0x4b7d67 / 0x4b7e19`、特效在 `0x4e281b / 0x4e28ac` 向 `0x514b40` 注册。特效先在 `0x4e2640` 取根节点，再于 `0x4e26f8 / 0x4e274f` 尝试读取障碍和时钟。两处绘制节点的回调均在原版 `ready` 内注册。

〔观测〕后端 `0x514ca5` 登记时已释放表的可变借用。`0x514e52` 重订阅时保留一个共享借用。两处传给 `0x515320` 的首参均为表的 Rc，其后是可空客户端、名称指针、长度和编号。初始两条登记、空客户端重订阅、打开回放、再次重订阅、追加登记的九次入口强计数依次为 `2,2 / 2,2 / 2,3 / 4,5 / 6`，停用后回到 1。〔推断〕复原端用关联函数接收这份强引用。原返回类型未知，布尔值供复原端检查是否安装。

〔观测〕Android `0x407580` 本体无项目行号，同组闭包 `0x407688` 有 `graphwar_backend.rs:359`，所以父方法组属于 `denom:in`。Linux 在 527 之外新增一个独立 `entry:no-loc`，Android 的 132 组不变。六张表共十个不同的槽入口，其中四个留在原 527，两个闭包体和四个消费入口在 [Linux 全局表](../fixtures/global_triage.tsv) 另列为 `L6-drawer`。

### 72.2 逐地址复核

[共享表](../fixtures/shared_entries.tsv)保留所有共用文件和行号的 F1。当前 32 处共 148 条。`location_module` 是历史行号归属，`recorded_parent` 是按历史落点找到的父方法。`role` 和 `detail` 记录外部证据支持的机器码职责，包括已发现的冲突。

| 类别 | 条数 | 判据 |
|---|---:|---|
| 泛型实例 | 65 | 弱调用 39、模块容器 20、客户端取模块 2、节点查询 4。按实参记录，仍共用泛型定义 |
| 父方法 | 20 | 13 个独立关卡入口、4 个按钮相关入口、特效初始化、士兵移除、客户端建连 |
| 闭包 | 23 | 关卡 22 条按生成器实参及共用入口记录所有关号，另有[连接线程](#267-连接入口的借用范围与线程捕获) 1 条 |
| 复用与消费入口 | 22 + 15 | 按按钮、加入房间、绘制和后端的回调表区分。只统计位于共享 F1 内的槽 |
| 归属表筛选 | 1 | Linux `0x4556f4 → 0x444fd0`、Android `0x49d50c → 0x468224` 都传入管理器 `+24` 的表、编号指针和 `+8` 的队列槽 |
| 已证伪的历史归属 | 2 | C-23 的参数元数据与方法注册。保留旧记录供追溯，行为归于注册代码 |

〔观测〕准备页八个按钮的两套入口均同时引用 `graphwar_setup_control.rs` 和 `graphwar_game_client.rs`。前者为 263、270、277、284、669、678、687、696 行之一，后者为 190 至 218 行间隔四行的对应请求。历史表选后者作为模块。原版真实虚表和闭包名支持前者作为定义位置。逐行检查覆盖这 16 条，未外推至所有多文件入口。

复跑时先生成当前四份派生台账，再执行以下检查。`shared_entries.py` 只核对同一落点的记录、源码体与已登记证据，原版调用要另跑相应的执行器。

```bash
P=.reference/venv/bin/python
"$P" re/tools/drawer_callbacks.py --history --check
"$P" re/tools/button_callbacks.py --history --check
for t in plane plane_state effect_drawer backend_subscription soldier_manager; do
    "$P" "tools/${t}_oracle.py" --check
done
python3 re/tools/shared_entries.py --check
python3 re/tools/test_shared_entries.py
"$P" re/tools/test_global_triage.py
```

## 73. 等待玩家与归属表查询

〔观测〕在 Linux `GraphwarBackend::setup_level`（`0x5147b0`）中，`+0x1e0` 的客户端先执行 `wait_for_players`，然后才把关卡键交给 `+0x60` 的服务端入口 `0x44f1f0`。等待逻辑有两项条件。

1. `0x517040` 从模块表取当前连接管理器，`0x51706c` 检查已连接，`0x51708a` 取连接号。
2. `0x517099` 取全局玩家管理器，`0x517118` 收集归属于该连接的玩家 ID。只要求结果非空。连接号可以为零，玩家 ID 恰好等于连接号也无法代替归属检查。

〔观测〕未就绪时先释放可变借用，保留连接管理器强引用，依次调用 `0x518400` 处理一帧和 `0x906f70` 睡眠 1 ms，再从模块表重新取连接。即使刚处理的帧已经收齐玩家也会睡这一次。`fixtures/client_wait_truth.jsonl` 前 12 组替换帧推进和睡眠，保留模块查询、借用、收集与循环。Linux `0x516fd0`、Android `0x4094ec` 和四版 Mac 的双架构均复核了有效的 0/1 连接标志。

后 5 组从 Linux 后端进入真实客户端、时钟和收发分派，在向服务端提交 `level_1` 时停下。线程、套接字与单调时钟由试验提供。每次睡眠推进 1 ms，末行另给 75 ms 的初始积累。次数仅描述这组输入下的轮询顺序。

| 输入 | 睡眠次数 | 退出时 tick | 本地玩家列表 |
|---|---:|---:|---|
| 首 tick 收齐 | 18 | 1 | [100] |
| 先到其他连接的同号玩家 | 35 | 2 | [100] |
| 分段交付 | 51 | 3 | [100] |
| 玩家先于握手确认到达 | 35 | 2 | [] |
| 单帧追赶 | 1 | 4 | [100] |

〔观测〕Linux `0x3bf230` 同时服务于 `GraphwarPlayerManager::get_players_from_connection` 和 `GraphwarSoldierManager::get_soldiers_from_owner`。Mac 2.0.60 的 `0xe37b0`（x86_64）及 `0xa2958`（arm64）各有两个同址的 `SpecFromIterNested::from_iter` 符号。两组泛型实参都含所属方法的过滤与映射闭包。这里只把共享收集器归入泛型实例。Linux `0x455660` 另有独立的士兵查询入口，三个图形请求路径都调用了它。

〔观测〕`fixtures/owner_queries.tsv` 的单位是 Linux 直接调用指令。先核对管理器实例的哈希表地址，再按原桶顺序筛选值并比对返回向量。36 个调用函数内的 59 处均有实测，26 处查玩家（45 次），33 处查士兵（1,400 次）。例如等待玩家、玩家移除、房主判定与聊天分别在 `0x517118/0x455306/0x4c2d4a/0x4d5215` 查玩家，准备页图标在 `0x4c3086` 查士兵。聊天样本只覆盖查询片段。关卡 5 的布阵验收从 `0x4a0de5` 借用士兵表，经 `0x4a0e1a` 求路径，`0x4a0e72` 取人类士兵，`0x4a0f5e/0x4a125a` 逐人重取对手。

```bash
P=.reference/venv/bin/python
"$P" re/tools/client_wait_oracle.py --history --check
"$P" re/tools/owner_queries.py --check
for t in game_client client_connection soldier_manager server_lifetime manager_sync campaign_open; do
    "$P" "tools/${t}_oracle.py" --check
done
"$P" re/tools/campaign_callbacks.py --history --check
cargo test --offline --test client_connection_truth
```

## 74. 准备页的房主、聊天与房名

〔观测〕`re/tools/setup_messages_oracle.py` 在 Linux 镜像内先执行 `ready`、启动客户端，再经真实接收分派和后端订阅运行 21 帧 `process`（`0x4d3180`）直至返回。每帧从虚回调 `0x4cf2c0` 进入，`0x424c90` 取得可变借用，`0x424d04` 经槽 `0x9bb7b8` 传入同一实例与帧间隔，返回后 `0x424d19` 归还借用。实验替代实例借用与归还、引擎、两个列表按钮与窗口尺寸，初始权限缓存设为未判定，省略 IP 标签，不创建队伍行。`fixtures/setup_messages_truth.jsonl` 记录了原始输入、玩家表顺序、本地列表、昵称缓存和引擎写入。

- 19 帧可见时，`0x4d449d` 与 `0x4d4d30` 分别为列表按钮和房名框调用 `is_leader_local`。按钮仅在权限变化或缓存失效时刷新，房名框每个可见帧都会设置可编辑状态。`0x3b2d47..0x3b2d77` 还在处理 `add_bot` 时查同一个客户端，缺客户端时跳过弹窗。
- `0x4c2b90` 的实参是客户端，`+0x40` 为模块容器。`0x4c2cdd` 求最小无符号连接号，`0x4c2d4a` 收集此连接的玩家，`0x4c2d5c` 只读第一人并在本地列表中查找。样本 `first-vs-min` 的同一连接下玩家顺序为 71、7，本地只登记 7，判定为假。不同散列种子可能改变顺序，回归分别覆盖固定原序和运行时实际桶序。
- `0x4d4f73` 检查聊天重绘标志，隐藏时也会执行。13 次重绘从新到旧，共查了 103 次发送连接。`0x4d5215` 调同一收集器，`0x4d5222..0x4d5336` 再求最小玩家号，所以上述样本取 7 的名字。`0x4d5349..0x4d5489` 在缺失时缓存名字，含空字符串。颜色取当前最小玩家号，若仍有该玩家却查不到颜色，跳过整条。连接下已无玩家时，已缓存名字的消息采用 `0x1c2dca` 的灰色 `[128,128,128]`。只改名或改色未见触发重绘。
- 〔逐位〕Rust 比对了 1,118 次富文本操作的序列、文本、字号、描边和颜色分量的 `f32` 位型，另核对每次清空和各条缓存名。字体大小用控件自身的宽度除以 50，零宽样本字号为 0。

〔观测〕`re/tools/setup_room_live.py` 用同一份脚本驱动 Linux 原版与复原场景。两端从 Battle 进入 IP 加入页，连到回环测试房间。按 21 帧记录检查聊天解析文本、权限、可见性与添加电脑弹窗。对本地成员混合的那一帧只检查弹窗与当次房名框的权限一致。另测 9 次房名框状态，原版记录见 `fixtures/setup_titles.json`。房主的本地输入不会被每次 `GameNameInfo` 覆盖，非房主会在 `0x4d4de4` 收到最新房名，包括空串。切换可见性后，延迟回调通过 `0x4c49a0..0x4c49f1` 重新取当前房名。此实验未比较公网握手延迟、像素或服务端权限。

〔观测〕在上述房间还没有玩家时，脚本只修改输入框显示，不触发 `text_changed`。仅停 `GraphwarSetupControl` 三帧，原版保留 `held`。仅停根节点三帧，房间控件把 `released` 改回 `Graphwar Game`。复原端曾由根节点代刷，两项结果相反。改由节点自身的 `IControl::process` 处理后，两种状态均一致。此处没有新报文，未验证暂停根节点时能否收到新房名。

```bash
P=.reference/venv/bin/python
for t in setup_control setup_messages setup_rows setup_chat setup_request play_text; do
    "$P" "tools/${t}_oracle.py" --check
done
cargo test --offline --test setup_control_truth --test setup_rows_truth
# 先导入 client 并部署扩展。此处用 Linux 临时网络命名空间限制自动发现。
unshare --user --map-root-user --net sh -c 'ip link set lo up && python3 re/tools/setup_room_live.py --check'
```

## 75. 清理旧玩家行与回放列表点击

〔观测〕四版 Mac 双架构的准备页 `process` 都调用两个 `HashMap<u32, Gd<Control>>::retain` 实例，闭包所属方法为 `GraphwarSetupControl::remove_old_players`。2.0.60 x86_64 调用点 `0x155c44 / 0x155e45`，arm64 为 `0x131270 / 0x1313fc`。见[实参和定位限制](19-android.md#8-从闭包实参找父方法)。

Linux `0x4d3180` 在 `0x4d33a8 / 0x4d3419` 获取玩家与队伍管理器。先扫描 `+0x170` 的 Team1 行，再扫描 `+0x1a0` 的 Team2 行。玩家存在才查询队伍（`0x4d35ea / 0x4d37fa`），队伍不匹配或玩家已离开就 `queue_free`。两次共享借用均在 `0x4d3929` 前释放。此处再获取管理器，`0x4d3acd` 按玩家表当前桶序查询队伍。复跑 24 帧夹具并另放六人，单帧两人互换队伍、两人离开、一人只收到玩家信息。先释放四行，换队者创建新行，迟到的队伍消息使新玩家在下一帧出现。只核对同一张表的相对顺序，不固定跨进程的哈希遍历顺序。

〔观测〕Linux 回放页 `process` 的展开信息覆盖 `[0x4c6f40,0x4c918b)`，共 8779 字节。`0x4c7c63` 分配 40 字节，`0x4c7cce` 安装 `0x95f150`。按钮实际收到表的 `+24` 消费入口 `0x4d9140`，`0x4d9147` 转调 `+32` 点击体 `0x4c69a0`。每次点击都重读目录和文件，`0x4c6a01` 发送事件向量。Android `0x4cac88` 与 Mac 具名点击体均指向 `GraphwarReplayScreenControl::update_replay_list` 的闭包。〔推断〕复原端把弹出文件名后的建行步骤放入这个父方法。未能从已内联的调用区间确定原始源文件中的精确起止行。

[槽表](../fixtures/replay_callback.tsv)固定 2.0.60。两种 Mac 架构上，2.0.53、54 的点击体捕获区 48 字节，重读后借用根节点并调用 `process_replay_button_pressed`。2.0.57、60 捕获区 40 字节，改为 `Sender::send`。历史版本只用于辨别差异。消费和切屏顺序见[点击回放后由谁决定切屏](#168-点击回放后由谁决定切屏)。

Linux 在 527 表外补记 `new` 和 `update` 的入口 `0x4c6b40 / 0x4c6cc0`。另将点击体和消费入口由邻居传播改为闭包及适配入口，两者不计入实现入口数。F1 与 Android 源码组分母均不变。

```bash
.reference/venv/bin/python re/tools/setup_rows_oracle.py --check
.reference/venv/bin/python re/tools/replay_control_oracle.py --check
.reference/venv/bin/python re/tools/replay_callback.py --history --check
.reference/venv/bin/python re/tools/test_global_triage.py
```

## 76. 从位置记录到实体节点

〔观测〕[后端事件表](../fixtures/drawer_callbacks.tsv)增加 `EntityDrawer::ready` 的六份捕获。Linux `0x4b41be` 在注册前置位。`0x95e318..0x95e3e0` 的六张表分别指向独立的 24 字节环境，共用 `+24 → 0x4d8b00` 和 `+32 → 0x4b4990`。用原版安装的每份捕获分别调用两种入口，检查场景前 `0x110` 字节里仅 `+0x108` 从 0 变 1。Android 和八个 Mac 切片也分别有六张表、同一对入口。Linux 全局表将这两个起点从引擎归属推断改记为闭包及消费入口，不改变 F1。捕获内的存储缓存及重复调用见 §390。

[节点记录](../fixtures/entity_sprite_truth.jsonl)的 15 帧实际执行了 Linux `process` 和四个 getter，替身只提供引擎接口、指定名字的纹理表和句柄。`0x4bb6b0 / 0x4bb0a0 / 0x4b9e70` 对各层分别查缓存、实体外观名和共享纹理。换外观、死亡、复活和移除后复用同一编号的记录按节点创建 tick 对比。`0x4b5409` 清标志后，`0x4b5446` 再取位置管理器，`0x4b548c / 0x4b5498 / 0x4b54a7` 调用 `0x444570`，`0x4b54b6` 调用 `0x444380`。逐表检查每个桶都在 `0x444658 / 0x444468` 查询了 `get_position`。方法名来自 [Mac 闭包实参](19-android.md#8-从闭包实参找父方法)。

401 份冻结回放中，按文件顺序合并同 tick 的连续记录，统计位置首次进入、至该组末尾仍在表内的 2274 个实例。移除后重新出现另计。按当时收到的类型与外观事件分类如下。此处不推算实际出现在屏幕上的帧数。

| 已收到的类型 | 外观齐全 | 皮肤和脸 | 仅皮肤 | 尚无外观 |
|---|---:|---:|---:|---:|
| 士兵 | 1579 | 31 | 10 | 442 |
| 靶子 | 0 | 0 | 127 | 0 |
| 尚未收到类型 | 81 | 0 | 0 | 4 |

〔逐位〕冻结回放 `1782640359` 的靶子 350 在 3515 收到死亡。Linux 原版 `set_visible` 的返回地址在显示时为 `0x4b9798`，隐藏时为 `0x4b521b`。实际显示帧可跨越多刻。第一轮读到的隐藏帧播放器 tick 为 3517，第二轮为 3516。原版与复原端在 Vulkan Forward+、1920×1160、2D 4× MSAA 下，[固定样本](../fixtures/entity_raster_truth.tsv) 3478、3597 与独立重采 3463、3590 的 `[1036,1100) × [508,572)` 区域 RGB 分别完全相同。仅校验靶子附近。两端的播放与跳转路径不同，士兵周围的回合环不在此区域。

```bash
.reference/venv/bin/python re/tools/drawer_callbacks.py --history --check
.reference/venv/bin/python re/tools/entity_sprite_oracle.py --check
.reference/venv/bin/python re/tools/entity_layout_oracle.py --check
.reference/venv/bin/python re/tools/entity_ring_oracle.py --check
python3 re/tools/entity_replays.py --snapshot .reference/replays/gw2-replays-snapshot/replays

work=$(mktemp -d)
screen="-screen 0 1920x1160x24 -nolisten tcp"
xvfb-run -a -s "$screen" python3 re/tools/entity_raster.py check "$work/check"
xvfb-run -a -s "$screen" .reference/venv/bin/python re/tools/entity_raster.py capture "$work/original"
python3 re/tools/entity_raster.py measure "$work/original" > "$work/new.tsv"
xvfb-run -a -s "$screen" python3 re/tools/entity_raster.py check "$work/new" --reference "$work/new.tsv"
```

采集器向独立用户目录只放入这一份回放。复原端走 `live_start_replay_path`，跳到实测暂停时刻，额外检查靶子皮肤节点的可见状态及另两层缺席。无头回归见 `client/tools/entity_replay_check.gd`。

## 77. 轨迹裁剪与计算确认

〔观测〕下行 `FunctionPoints`(37) 经过两条路径。直接分派在 `GraphwarRemoteEventHandler::handle_function_points_event` 查函数和队伍。有任一项缺失时，两个查询仍然发生，随后停止。齐全时按模式算点，按队伍方向裁剪，写回函数表。另有订阅者 `GraphwarGameStateManager::handle_function_points`（Linux `0x4758b0`）在处理队列时按**士兵号**摘除 `pending_fire`。它只接受状态 3 和 4，表空就发 `FunctionsCalculated`(38)。

〔逐位〕Linux `0x3e2d5a / 0x3e44aa → 0x3cae50`，Android `0x3e7234 / 0x3e8754 → 0x3bc244`。Mac 四版双架构均有两处调用，两个 `Vec<Vector2D<f64>>::retain` 闭包同址。2.0.60 x86_64 为 `0x18cf1d / 0x18e9bb → 0xd9f50`，arm64 为 `0x92060 / 0x93720 → 0x99c4c`。[十组输入](../fixtures/function_sync_truth.jsonl)在上述十份原版代码上得到相同的向量长度、点序和坐标位型。Team1 取 `start_x ≤ x ≤ end_x`，Team2 交换端点。反向区间、NaN 端点不留点，x 为 NaN 的点也被剔除。±0 相等，y 的 NaN 载荷原样保留。Rust 测试在两队各跑一遍。输入直接给裁剪器，另有 [Linux 完整分派](../fixtures/remote_dispatch_truth.jsonl)中的六例以受控采样结果核对查询、方向和写回。原版常规计算器到客户端写回的对照见[§167](#167-客户端下行取用顺序与入队前后)。

〔观测〕上行 38 的发送方由连接提供。`GraphwarGameStateManager::set_function_calculated` 只在状态 4 按**连接号**从 `sync_waiting` 去掉全部匹配项。Linux `0x3dfe70` 查状态，`0x3e1675` 写回长度，表空（含原本就空）在 `0x3e1688` 调 `execute_results`。[上行夹具](../fixtures/client_remote_dispatch_truth.jsonl)中的 14 例覆盖其他七个状态及留项、重复和空表。2.0.57、60 两架构的上行分派均直达带有该闭包名的 `Vec<u32>::retain`。2.0.60 x86_64 `0x189e14 → 0xda180`、arm64 `0x8f9e0 → 0x99e58`。其中还有断线、移除实体等别名，断线有独立的服务端条件。〔推断〕根据分派侧的列表偏移及使用者分配父方法。原始参数形式与是否返回值未知。两个闭包父方法没有单独计为 Linux 实现入口。

〔观测〕[回放夹具](../fixtures/replay_player_truth.jsonl)的三组 `sync_` 输入完全相同。17 条事件中 tick 4 收到 37，紧跟状态 4，tick 10 切换到状态 5。Linux 在 `0x4758b0` 入口记录状态和待发名单。表末列是处理至执行阶段后的名单，两种复原入口逐步核对。

| 路径 | 订阅者读到的状态 | 入口待发 | 执行阶段待发 |
|---|---|---|---|
| `sync_seek` 跳到下一检查点，逐条处理队列 | 3 计算中 | 空 | 107 |
| `sync_play` 先派发到 4，再推进到 10 | 4 同步中 | 107 | 空 |
| `sync_skip` 一帧读入到 10，之后进一拍 | 5 执行中 | 107 | 107 |

跳转时，状态 4 重填名单发生在处理 37 之后。分帧播放时，重填在前，随后处理 37。跳过同步阶段时，处理 37 已错过可摘除的状态。测试没有渲染画面。比较待机环时要同时记录播放入口和帧间隔。

```bash
PY=.reference/venv/bin/python
for t in function_sync remote_dispatch client_remote_dispatch replay_player; do
    "$PY" "tools/${t}_oracle.py" --check
done
cargo test --offline --test remote_dispatch_truth --test client_remote_dispatch_truth --test gsm_c2s_e2e_truth
cargo test --offline --lib backend_clock_queue_and_manager_state_follow_original -- --nocapture
```

## 78. 特效创建与回收的借用顺序

〔观测〕扩充[第 34 节](#34-特效调度和粒子字段)的 Linux `0x4e2f80` 探针。三段输入共 28 帧，创建和回收在同一帧内使用不同的模块借用。

| 操作 | Linux 调用点 | 读写 |
|---|---|---|
| 刷新缓存 | `0x4e3152 / 0x4e31af` | 保存障碍、时钟的 Rc，供 Tick 回调使用 |
| `EffectDrawer::add_new_effects` | `0x4e320c / 0x4e326e / 0x4e32ca` | 另取特效、障碍、时钟三个 Rc，共享借用，取当前 tick |
| 待处理 ID | `0x4e3397 / 0x4e371b → 0x3cb080` | 先找首个应移除项，再压紧余项。两处各执行 19、6 次 |
| `EffectDrawer::remove_expired_effects` | `0x4e343e / 0x4e346f / 0x4e3494` | 三个临时借用均已释放，重新获取时钟。未暂停时进入 `0x444200`，共 8 次 |

〔逐位〕`0x3cb080` 的四个捕获指向特效表借用、当前 tick、障碍表借用和节点 `+48` 的组表。逐项对照输入 ID。按障碍、时钟、特效表顺序，这批输入的强引用计数在构造时为 `3/3/2`，重新取钟前为 `2/2/1`，回收时为 `2/3/1`。对应的共享借用计数为 `1/1/1`、`0/0/0`、`0/1/0`。Rust 测试检查构造期间的三项借用和引用数，以及帧末释放情况。复跑原版 75 步，15 次构造、62 次组步进的 273,152 字节已定义字段在默认构建和优化的 GDExtension 构建均一致。

〔观测〕[retain 调用表](../fixtures/retain_sites.tsv)按返回地址反查 Linux 全部直接调用点，核对所属函数区间。轨迹裁剪、特效和实体共五个起点、九处调用，97 次实过。Mac 四版双架构下，特效创建的具名外层路径为 `Vec<u32>::retain::<…>::{closure#0}`，每次只处理一个 ID。其余四个入口是容器的 `retain` 实例。特效回收只在 Mac x86_64 有对应独立入口。〔推断〕按 Linux 实际入参、调用者及 Mac 类型归入标准库特化。`0x3cb080` 原先由邻居推断为游戏逻辑，其余三条原归于引擎，一条未知。这五个入口均未加入实现分子。

```bash
PY=.reference/venv/bin/python
"$PY" re/tools/retain_sites.py --check
"$PY" re/tools/macos_retain.py --check
"$PY" re/tools/test_global_triage.py
```

完整粒子字段流对照命令见 §34.3。

## 79. 音频订阅和三次时钟查询

〔观测〕`GraphwarAudioControl::new` 内联 `subscribe_to_events`。[订阅表](../fixtures/weak_callbacks.tsv)从 Linux 实际注册的四个捕获取出消费和重复调用槽。Android 在 `0x4c4964` 中核对表引用及闭包符号。Mac 四版双架构从同名构造器取表，同时核对两槽的具名路径、序号与传给 `WeakCaller::call` 的目标。事件注册顺序依次为特效、士兵、移除、状态，Linux 与 Android 均不能按函数地址排序代替。

〔逐位〕十个切片分别执行四对入口，共 80 次。令强计数为 0，观察弱计数从 3 增至 4，传给 `WeakCaller` 的目标、方法和事件指针逐项相符。返回时可重复调用槽为 3，消费槽为 2。Linux 的 `0x4d9480` 有独立 FDE，未进入 Ghidra 13,263 个起点。其余三处消费入口还各有一个内部切段。全局表的 `L6-weak` 记录四个闭包体、三个消费入口和三个切段，其中 `0x4d9206`、`0x4d8cdf` 原由邻居推断为游戏逻辑。独立方法数保持不变。

〔观测〕Linux `process` 在[第 44 节](#44-音频控制器与客户端订阅)的 35 个有客户端的处理帧里都使用下列顺序。无客户端的一帧跳过整段。按函数管理器、时钟顺序给出两份 RefCell 的共享借用计数。

| 阶段 | 获取模块 | 观察点 | 共享借用 |
|---|---|---|---|
| 创建函数音源并清理非活跃项 | `0x4bfe61 / 0x4bfeb0` | `0x4c030e → 0x4449b0` | 1、1 |
| 根据暂停位决定是否推送样本 | `0x4c03b1 / 0x4c03fc` | `0x4c0427 / 0x4c0457` | 1、0 |
| 播放一次性音效并清理 | `0x4c0bfd` | `0x4c0cd5 → 0x3caef0` | 0、1 |

Mac 的 `HashMap<u32, FunctionAudioData>::retain` 和 `Vec<EffectAudioData>::retain` 分别带 `create_new_function_audios`、`process_effect_audio` 的闭包路径。Linux 两处各执行 35 次，与[第 78 节](#78-特效创建与回收的借用顺序)合计七个容器特化或适配入口、十一处直接调用、167 次实过。

〔逐位〕复原端的 [Rust 记录器](../tests/support/audio_control.rs)使用控制器注册的四个弱订阅，记录资源创建、播放和析构，不另维护播放器队列。原版八组 55 步包括 35 次创建、35 次释放、16 次播放及 11 个缓冲区的 275 帧立体声浮点位串。原版载荷和测量边界同 §44。真实场景的音源生命周期另见[客户端记录](16-client.md#111-音频控制器和播放器的所有权)。

```bash
PY=.reference/venv/bin/python
"$PY" re/tools/weak_callbacks.py --history --check
"$PY" re/tools/weak_specializations.py --history --check
"$PY" re/tools/audio_control_oracle.py --check
"$PY" re/tools/retain_sites.py --check
"$PY" re/tools/test_global_triage.py
cargo test --offline --test graphwar_audio_control
cargo test --offline --features gdext-bindings --test graphwar_audio_control
```

## 80. 命中排序和去重

〔观测〕四版 Mac 的两个架构均在 `GraphwarShotCalculator::calculate_shot_results` 调用的稳定排序特化中保留了 `remove_duplicate_hits::{closure#0}` 和 `sort_by`。2.0.53、2.0.54 另有调用 `Vec<GraphwarShotResult>::retain` 的具名实例，参数指向同一方法的 `{closure#1}`。2.0.60 的循环在 x86_64 `0xe0a2b..0xe0ca1` 和 arm64 `0x9eef8..0x9f0cc`。〔推断〕按 Linux 的向量移入和返回槽恢复为接收并返回 `Vec` 的方法。原始参数名和可见性未知。

〔逐位〕用 `.reference/venv/bin/python re/tools/contact_order_oracle.py --check` 重跑 [26 组合成输入](../fixtures/contact_order_truth.jsonl)。Linux `0x3c4876..0x3c4bdb`、Android `0x3b6ae0..0x3b6d3c` 执行从接收向量到释放集合的指令。在查哈希种子前读排序结果，最后读保留的前缀。Mac 分别执行排序和去重，给空集固定种子，保留扩容操作。用每项最后 8 个未用字节携带输入序号，两端各放 32 字节哨兵。10 个镜像上排序后的 1403 条和保留的 787 条记录逐字节一致。Windows DLL `RVA 0x1b0430` 仅比较其中长度 2 至 20 的 9 组排序结果。Rust 测试比较去重后的有效字段，包括距离的浮点位型。填充区只用于跟踪原版记录的先后。

〔观测〕[十个通用函数](../fixtures/contact_sites.tsv)在 Linux 和每个 Mac 切片上逐例核对访问数，各计 3638 次。七个排序函数含短表插入排序和长表 `driftsort_main` 及其下游。其余三个位置为整数哈希、插入和扩容。Linux `0x43e390` 的另外两处调用用接收事件及添加靶子的原版入口单独验证。`0x47dec0` 的 228 个直接调用点仅列这条路径上的 5 个，未逐个认定其它调用方的键类型。另测三对种子各七个整数，Linux、Android 和八个 Mac 切片返回相同的 64 位值。

`re/tools/global_triage.py` 的 `L6-contact` 在原有传播之后标记这十条。原有 6 条未知、2 条标准库和 2 条推断的游戏逻辑归入标准库及容器特化。没有为内联的 `remove_duplicate_hits` 增列独立入口。完整扫描与评分的前后关系另用 `.reference/venv/bin/python re/tools/evolutionator_oracle.py --check` 校验，控制变量和攻略含义见[目标扫描](05-shot-pipeline.md#7-结算结果与目标扫描)。

## 81. 开局两次取键

〔观测〕Linux `GraphwarGameStateManager::start_game` 在 `0x46fa55`、`0x46ff8f` 两次调 `0x3bea40`，另一个调用方是 `remove_all_players` 的 `0x473832`。八个 Mac 切片的同址符号都携带 `Keys<u32, u32>` 和这三个闭包所属的方法名。2.0.60 x86_64 的三处调用为 `0x1803a6`、`0x18090e`、`0x1840c2`，均指向 `0xe4200`。两份初始化放回 `GraphwarTurnManager`。三个收集点现均使用 `Map<Keys<…>, …>`，见[开局如何使用线程随机数生成器](#219-开局如何使用线程随机数生成器)。闭包的原始拼写仍属〔推断〕。

〔观测〕`.reference/venv/bin/python re/tools/turn_initialization_oracle.py --check` 记录了 [5 对连续开局](../fixtures/turn_initialization_truth.jsonl)。玩家表两次只在收集时共享借用。洗牌时未锁回合数据，42 次队伍查询和左旋取随机数时持锁。36 次士兵表扫描时未锁，36 次写入时重新持锁。`0x470266` 调用 `next_turn` 时回合管理器仍被可变借用，`0x47027c` 调用 `set_state` 时已释放。

两个控制样本只在第二次开局的 `0x46ff12` 换入预置的完整玩家表。先读 `[7,4]`，再读 `[99,4]`，出场序仍为 `[7,4]`，写入顺序为 `[99,4]`。旧玩家 7 的条目仍在。这个操作用于鉴别循环来源，实际网络能否在两次读取之间改变表为〔未知〕。常规样本保持两次输入相同。Rust 测试按原始桶序与新表桶序一一映射编号，输入原随机字，再比较游标、名单和首回合事件。原有的 `re/tools/turn_manager_oracle.py --check` 继续独立校验。

〔逐位〕[六处调用](../fixtures/turn_sites.tsv)核对两份 ELF 的调用点并在 Linux 实际触发。另在 Linux、Android 和八个 Mac 切片上各执行 5 种键布局、20 次新插入和 5 次替换。各端按桶序返回相同的键，替换返回各自原来的 32 字节 `TurnHolder`。首次插入时返回槽首字在两个 ELF 上为 `0x8000000000000000`，在 Mac 为 `0xffffffffffffffff`。2.0.60 Mac 在 `0x180acd`、`0x873dc` 调用后分别用 `cmp`、`cmn` 检查全 1。历史 `set_turn` 的独立具名入口仅在 2.0.53 和 2.0.54 双架构核对。三个 Linux 起点归为通用容器特化，均不计入新手写方法。

## 82. 分词入口与迭代器寿命

```bash
.reference/venv/bin/python re/tools/math_function_oracle.py --check
.reference/venv/bin/python re/tools/macos_parser.py --history --check
.reference/venv/bin/python re/tools/math_function_native.py --check
```

〔观测〕Mac 四版双架构各有三条符号把 `MathFunction::create_regular_notation_tokens::{closure#0}` 嵌进 `Map<Matches, _>`。外层分别是 `Vec<&str>` 的收集、迭代器的 `next` 和析构函数。下表是 2.0.60 构造函数和被调用的四个特化入口。Linux 用 ELF 虚拟地址，Mac 用各切片的未滑移地址。

| 入口 | Linux x86-64 | Android arm64 | Mac x86-64 | Mac arm64 |
|---|---|---|---|---|
| `MathFunction::new` | `0x4ed670` | `0x446c4c` | `0x8f200` | `0xb7e28` |
| 收集 | `0x3bf430` | `0x3b43b8` | `0xe3130` | `0xa27bc` |
| 迭代 | `0x3bdc10` | `0x3b27bc` | `0xe4860` | `0xa3808` |
| 释放迭代器 | `0x3c7cb0` | `0x3b9a38` | `0xdb630` | `0x9b3bc` |
| 释放正则 | `0x501560` | `0x4583d8` | `0x8bc80` | `0xb5154` |

〔观测〕每个构建分别运行[同一批](../fixtures/math_function_truth.jsonl) 81 条表达式，共 946 次匹配、1,027 次 `next`。Linux 在 `0x3bf44a` 读首项，随后在 `0x3bf528` 循环。79 条有匹配的输入从 `0x3bf565` 释放迭代器，空串与 `?!🙂` 从 `0x3bf59b` 释放。分词后处理相邻项，再从 `0x4edcad` 调 `0x501560` 释放正则。两个 Mac 目标切片在 `0x8f801`、`0xb8370` 释放正则，非空时才在 `0x8f87a`、`0xb83b0` 进入递归转换。Linux 的另外三个释放调用点在这批样本内未触发。四个特化归在 `L6-parser`，不另计手写入口。

〔逐位〕十个原版构建逐条比较匹配片段、词元标签、常量的 64 位载荷、转换前的中缀序列及返回的前缀序列。Mac 使用原版正则代码，宿主提供单线程存储、固定随机字节及内存操作。另在 Linux 原生 CPU 对比复原端的 7,106 条构造公式与 16,821 条回放公式，各取七组求值参数，结果见[求值对照](03-function-language.md#72-本机-cpu原版导入的数学库与模拟器)。跨平台分词对照不涵盖超越函数实现。

〔推断〕由正则对象释放点推定相邻改写仍在该父方法内。方法名有符号支持，参数所有权及内联前的返回类型仍为〔未知〕。

## 83. 崩溃日志与编译期版本

```bash
.reference/venv/bin/python re/tools/panic_hook_oracle.py --check
.reference/venv/bin/python re/tools/crash_report_oracle.py --check
.reference/venv/bin/python re/tools/macos_closures.py --check --source
cargo test --offline --test panic_hook_truth --test crash_report_truth
```

〔观测〕Linux `GraphwarRootNode::ready` 在 `0x3a2e4f` 调 `Backtracer::install_panic_log_hook`，`0x3a2e7e` 才调报告发送入口。下表的六个构建各运行 16 例。只替代宿主交互，包括 Godot 单例、文件、线程、时钟及旧钩子的交接。原版代码负责缓存、安装闭包、拼接、截断、调用旧钩子。为 `PanicHookInfo` 提供固定位置和三种测试载荷，使用各自的 `Display`。未接触个人日志或联网。

| 构建 | 安装 | 捕获 16 字节的表 | `call_once` | `call_mut` 与 `call` | 版本函数 |
|---|---|---|---|---|---|
| Linux | `0x4b8bd0` | `0x95e660` | `0x4d8960` | `0x4b8fe0` | `0x44e6f0` |
| Android | `0x4becec` | `0x85ad38` | `0x4d58ac` | `0x4bf058` | `0x3913e4` |
| Mac 2.0.60 x86-64 | `0x4ba80` | `0x764f80` | `0x4b480` | `0x4ad50` | `0x583cf0` |
| Mac 2.0.60 arm64 | `0xed6bc` | `0x70c4a0` | `0xecf44` | `0xec914` | `0x4c95f0` |
| Mac 2.0.57 x86-64 | `0x17c650` | `0x76c398` | `0x17bf70` | `0x17b7e0` | `0x58daa0` |
| Mac 2.0.57 arm64 | `0x10af40` | `0x706c48` | `0x10a7c8` | `0x10a198` | `0x4b4aec` |

〔逐位〕[文件夹具](../fixtures/panic_hook_truth.jsonl)用 `padding` 表示连续的 ASCII `X` 字节。比较调用顺序和每次送给写入函数的最终文本，2.0.57 唯一替换为自身版本号。Linux `0x4b911e` 和 Android `0x4bf160` 检查旧文本长度。旧测试漏掉了非空分支。只有读取失败或长度为零才追加版本行，空白也算非空。10,239 字节旧文件能再写一个 ASCII 字节，已有 10,240 字节时跳过写入。四字节字符能容纳 0、1、2、3 个字节时全部舍弃，能容纳 4 个时整个保留。无论写入失败还是超限都转交旧钩子。

〔观测〕重复安装仍查询路径和 OS，保留首次结果。第二个钩子调用第一个，两个写入完成才到原来的钩子。Rust 回归在子进程里实装，触发命名线程、匿名线程和不可写路径。复原端在主线程的无参安装方法中查询 Godot 路径和系统名，工作线程不访问 Godot。钩子本身只写本地日志。后续启动时的发送条件见[§236](#236-崩溃报告的启动与发送)。

〔逐位〕另对四版 Mac 双架构和两份 ELF 直接执行 `graphwar_version_get_full_version`。各自得到对应包版本，长度 6、容量 8。2.0.53、54 只参与版本核验。Linux 在 `0x3a4723..0x3a47f9` 用相同的三段字面量构造 `VersionLabel` 文本，截获 `set_text` 输入为 `2.0.60`。复原端 `client/tools/server_lifetime_check.gd` 在进树前临时覆盖项目版本，确认标签不变。〔推断〕内联段出自同一自由函数，原始字符串拼接语法未知。

〔观测〕相对 `b40cec8`，Linux 新增安装和版本两个独立入口。`L6-panic` 的闭包、按值调用入口与它的内部分段均单列。因而字符串线索减少一条。Android 最后一组分层锚点改为同类型方法。四版 Mac 的 123 个闭包父方法键均能在本模块同类型下查到，检索结果仅用于定位。

## 84. 管理器回调与实际方法参数

```bash
.reference/venv/bin/python re/tools/manager_constructor_oracle.py --check
.reference/venv/bin/python re/tools/manager_callbacks.py --check
.reference/venv/bin/python re/tools/manager_sync_oracle.py --check
.reference/venv/bin/python re/tools/test_global_triage.py
cargo test --offline --test manager_callback_truth --test manager_sync_truth
```

〔观测〕在两端 ELF 完整构造客户端，从 21 个管理器的 69 条订读取出 46 张回调表。转发 24 种请求共用一张。按表的 `+24` 消费入口和 `+32` 闭包体分别执行。强引用已耗尽时，两条路径在弱引用数为 3 时进入，消费入口返回后剩 2，闭包体返回后仍为 3。另用活对象记录 Linux 的实际方法参数与借用状态。32 个闭包传事件，14 个走 `call_0`。详见 [46 对槽](../fixtures/manager_callbacks.tsv)。

〔观测〕Mac 四版均按构造器取表，核对闭包序号、捕获大小、两槽具名符号和运行时参数。下表为直接进入具名 `WeakCaller` 并读到目标指针的组数，分母均为 46。未进入的格子在台账中留 `-`。2.0.53 的两架构给出全部名称，其余能读到的方法名均相符。旧版名称只用作定位依据。

| 构建 | x86_64 | arm64 |
|---|---:|---:|
| Mac 2.0.53 | 46 | 46 |
| Mac 2.0.54 | 44 | 42 |
| Mac 2.0.57 | 33 | 33 |
| Mac 2.0.60 | 33 | 31 |
| Linux / Android 2.0.60 | 46 | 42 |

〔观测〕Android 将下列四个方法内联进闭包。Linux 对应的 `panic::Location` 落在独立方法内，方法指针可以与回调表区分。相对 `e2d0f78`，首行名称保留，第二、三行纠正了原闭包归属，末行去掉误配的 `panic_cold_explicit` 后缀。覆盖表仅为这三处启用 `manager_callback` 来源。

| 管理器 | 方法 | Linux 表 | Linux 闭包体 | Linux 方法 | Android 闭包体 |
|---|---|---|---|---|---|
| Target | `send_all_info_events` | `0x957e88` | `0x4658f0` | `0x465780` | `0x3da9bc` |
| Target | `handle_entity_removed_event` | `0x957eb0` | `0x4658d0` | `0x465870` | `0x3daca0` |
| EntityEffect | `send_all_info_events` | `0x959c10` | `0x478470` | `0x4782f0` | `0x3e9c58` |
| EntityEffect | `handle_entity_removed_event` | `0x959c38` | `0x478450` | `0x4783f0` | `0x3e9ac4` |

〔逐位〕在上述十份镜像中按同一合法桶布局、队列初值和输入执行[六组活对象样本](../fixtures/manager_callback_truth.jsonl)。26 步的表长和出队的标签、ID、特效类型及顺序一致，含队列绕回、空表、重复删除、`0` 和 `u32::MAX`。只比较已定义字段。复原端使用随机哈希种子，Rust 回归按多重集核对载荷。〔观测〕直接把事件 14 送到重发槽，仍重发整表。反向把事件 5 送到移除方法，Linux 在 `0x4658c8` 和 `0x478448` 进入显式 panic。正常总线没有这样路由。

〔观测〕92 个 Linux 槽入口各有独立 FDE。其中 46 个闭包体和一个消费入口 `0x520020` 是 Ghidra 起点，归入 `L6-manager`。其余 45 个仅随表登记。相对 `e2d0f78`，原未知 26 条、区域推断 20 条、邻居传播 1 条转到回调类，F1 和独立实现入口数均不变。〔未知〕优化前的完整形参名和源代码写法。

## 85. 服务端和界面的弱引用回调

```bash
.reference/venv/bin/python re/tools/subscriber_slots.py --check
.reference/venv/bin/python re/tools/server_connection_oracle.py --check
.reference/venv/bin/python re/tools/player_grid_oracle.py --check
.reference/venv/bin/python re/tools/play_subscription_oracle.py --check
.reference/venv/bin/python re/tools/weak_callbacks.py --history --check
.reference/venv/bin/python re/tools/manager_callbacks.py --check
cargo test --offline --test server_connection_truth --test player_screen_cutover_truth
```

〔观测〕[回调表](../fixtures/subscriber_slots.tsv)按实际注册顺序记录 Linux 和 Android 两份 ELF、Mac 2.0.60 两架构的表地址和调用槽。另用 Mac 2.0.53、54、57 双架构核对闭包序号和方法实参。每张表的捕获大小均为 8 字节。各版本都执行了接收引用和消费闭包两种入口。重复探测同一地址前清除 Unicorn 该处的翻译缓存，避免漏记此前已在无钩子状态下翻译的调用。

| 注册位置 | 表数 | 不同入口对 | Linux 执行结果 |
|---|---:|---:|---|
| `GraphwarServerConnectionHandler` | 7 | 6 | 43 条订阅。`0x956fc8` 和 `0x956ff0` 都经 `0x45ac70` 定向转发，最后一张表接 37 种广播 |
| `GraphwarLobbyControl` | 2 | 2 | 按钮传字符串，回调通过 `call_0` 分别选本地或全球 |
| `GraphwarPlayerScreenControl` | 3 | 3 | 57 份订阅来自三个加载方法。参数为字符串地址和长度 |
| `GraphwarPlayScreenControl` | 2 | 1 | 表 `0x953a68`、`0x953aa8` 共享 `0x3e6190` 和 `0x3dcb90`，后者跳到 `0x3d22a0` |

〔观测〕服务端 `0x45ad10` 经 `0x3d21b0` 将事件传给 `handle_clear_bans_request_event`。在原版接收两条连接、加入一条封禁记录后，单独调用 `0x45a6b0` 并将事件实参指向未映射页，未发生读取。结果为封禁集合清空，两个连接号到地址的映射未变。复原端保留参数，直接投递不同事件也不按标签分支。

〔观测〕原版 `0x45acd0` 经 `0x3d2a70` 用无参 `tick`。复原端在[逐流核查](#93-服务端连接表与逐流取时)后把共享随机流与接入计数移出回调，七张服务端表各自仅捕获自身弱引用。定向转发的 Rust 测试核对实际写入及断线事件，已移除诊断布尔返回。

〔逐位〕对局页以初始强引用 1、弱引用 5 和空白数据区运行两种事件。十份镜像中，两个槽都只将数据区 `+0x8b` 置 1，引用计数另验。没有把事件指针解释成独立方法地址。〔观测〕Mac 的 `#2`、服务端的 `#4` 均出现两张表共用同一对槽。〔未知〕折叠前各闭包的完整源码写法。

〔观测〕相对 `00082f9`，11 个未知起点转入 `L6-subscriber`，其余 13 个槽入口只有 FDE。与[管理器](#84-管理器回调与实际方法参数)和[音频](#79-音频订阅和三次时钟查询)合计覆盖 [WeakCaller 登记](../tools/weak_specializations.py)中的 62 个不同闭包体。玩家页的点击、落盘和重新进页另见[客户端验收](16-client.md#112-玩家页点选和重新进页)。

## 86. 外观段位和队伍配色

```bash
.reference/venv/bin/python re/tools/manager_callbacks.py --check
.reference/venv/bin/python re/tools/appearance_sync.py --check
.reference/venv/bin/python re/tools/color_selection.py --check
.reference/venv/bin/python re/tools/server_connection_oracle.py --check
cargo test --offline --test appearance_sync_truth --test graphwar_color_manager --test graphwar_graphics_manager --test graphwar_rank_manager
```

〔观测〕第一组把相同输入交给 Linux、Android 和四版 Mac 双架构的订阅闭包及业务方法。每份映像执行外观 19 步、段位 15 步、颜色 10 步。`NewConnection` 不传给重发方法，`EntityRemoved` 原样传给删除方法。另向 Linux 三个删除方法传错标签，分别在 `0x469347`、`0x454ee0`、`0x4655d0` 触发显式 panic。未执行展开。

〔逐位〕[44 步的 45 条事件](../fixtures/appearance_sync_truth.jsonl)比较标签、实体、有效载荷和表长。三张外观表按 51、53、55 重发。对拍 Rust 时只在同一张表内忽略随机桶序。外观 setter 让表沿用输入的指针、容量和字节，队列保存副本。用带额外容量的空串、中间含零的 UTF-8、替换和重复删除区分两者。在 Mac 另查到旧分配的释放。段位按 `Option<u32>` 对照，`None` 忽略空闲字，`Some(0)` 保留。颜色使用预置表，另在 Android 和 Mac 2.0.53、54 的两架构直接调用 `set_color` 检查覆盖和重发。

〔观测〕Linux 队列已有读借用时，`set_skin_graphics` 在 `0x468d44` 进入借用失败路径，皮肤表还为空。`set_rank` 到 `0x45513f` 时已有新记录。两者都未入队。该合成反例约束写入顺序。

〔逐位〕[选色矩阵](../fixtures/color_selection_truth.jsonl)使用原版构造器。每队按 64 个占用掩码、6 个起点检查颜色、61 号事件、原键覆盖及随机流位置。随机输入替代线程状态访问器，保留原版取数指令。十份映像各核对 768 个组合和 2 个缺池样本。额外把 Linux 的一个池长改为 0，确认取完两个字后到 `0x46502d`，此时没有发事件。该输入不由正常构造产生。选色规则见[战役与队伍](10-campaign.md)。

〔观测〕Linux `0x5241e9`、Android `0x419148` 实际调用初始化。另执行 `0x465070`、`0x49c660` 和 Mac 2.0.57、60 的四个具名入口，六处返回表与十个构造器的队伍、颜色、长度及容量一致。四版 Mac 均保留 `HashMap<GraphwarTeam, Vec<GraphwarColor>, RandomState>` 的插入实例，2.0.60 arm64 `0x843c0` 使用 `rand::random::<usize>`。复原端仍显式注入随机源，未恢复原版线程局部状态的所有调用关系。

相对 `f101f47`，只有 `0x465070..0x46545e` 从未知转为有执行证据的表外入口。S4 对照差 237 行。Linux 实现入口 498 条（426 + 70 + 2），待查线索 381 条。新增项已包含在 Android 132 组中。

## 87. 队伍数据与四类管理器的重发和移除

```bash
.reference/venv/bin/python re/tools/owner_sync.py --check
.reference/venv/bin/python re/tools/manager_callbacks.py --check
cargo test --offline --test owner_sync_truth --test graphwar_team_manager --test graphwar_player_manager --test graphwar_soldier_manager --test plane_drawers_slice2_truth
```

〔观测〕沿用 §84 的虚表，分别在 Linux、Android 和四版 Mac 双架构执行玩家、士兵、队伍、位置的原版构造器。用构造出的对象合成 Weak 环境、填入已知桶和从槽 15 开始的 16 槽环形队列，调用实际 `FnMut` 入口。`fixtures/owner_sync_truth.jsonl` 中的四组重发和移除共 54 步、90 条出队事件，十份映像一致。另四组写入、覆盖和重发共 27 步、42 条事件。队伍与坐标的写入在十份映像执行，玩家与士兵的独立写入只在 Android 和 2.0.53、54 的四份 Mac 映像执行。每步只收集本次入队的事件，未递归派发。

〔逐位〕对照状态表、重发顺序和各载荷的有效字段，包括坐标的正负零和 NaN 载荷。Linux 玩家回调 `0x455250` 只在同连接最后一名玩家离开时发 `ConnectionRemoved`。原因缺省时 ELF 和 Mac 的首字分别为 `1 << 63` 和 `u64::MAX`，先分别校验再按 `None` 比较。士兵回调 `0x4556d0 → 0x444fd0` 删掉键或所属玩家等于目标的行，对所属玩家命中项再发移除，包括合成的键值相同项。

〔观测〕四个移除回调都接收事件并自行核对变体。错误标签在 Linux 分别到达 `0x455389`、`0x45570e`、`0x3c1f6b`、`0x3c6c1f` 的失败分支。队伍重发 `0x3c1fa0 → 0x3c1cf0` 传入事件但未读其内容。玩家 `0x455160`、士兵 `0x455570` 和位置 `0x3c6a10` 重发使用零事件参数。

〔观测〕在 `add_event` 入口读取锁状态。队伍事件 24、25 仍持锁，坐标事件 26 已解锁。ELF 从 Arc 分配起点 +24 读表，Darwin 为 +32，后者在单线程下跟踪 pthread 互斥量调用。另在 Linux `0x3c6a29 → 0x3c66a0` 取键后、`0x3c6a77 → 0x3c62b0` 首次查值前，把键集从 `{0,7,9,u32::MAX}` 置换为 `{7,12}`。四个旧键各查一次，只发 7 的新坐标，三项位型为 `[88,99,1 << 63]`。此实验只检验取键和取值的顺序，未模拟系统线程竞争。

〔观测〕八份 Mac 映像的符号均含 `Mutex<GraphwarTeamData>` 与 `Mutex<GraphwarPlanePosData>`。Windows 2.0.60 COFF 中两种数据的 `new` 共用 PE VA `0x1800cd770`，`GraphwarTeamData::get_team` 独立于管理器，位于 `0x1800cd7d0`。按 DLL 指纹装载，模拟 `0x1800e2700` 的 TLS 访问，在预填 `0xa5` 的 48 B 区域执行构造并检查空表、散列种子和初始缺项。

〔逐位〕Windows 数据查询在 19 个表状态各查 7 个键，133 个低字节与 Linux `0x3c2120`、Android `0x499798` 及八份 Mac 的管理器查询一致，两个队伍为 0、1，缺项为 2。Windows 仅在模拟器中执行上述数据方法。〔推断〕单表字段暂名 `teams`，由 32 B 管理器和计算线程共享。本次恢复数据类型及方法边界，没有据此增列 Linux 独立函数。

## 88. 本机连接号、机器人和首次资料请求

```bash
.reference/venv/bin/python re/tools/local_player_oracle.py --check
.reference/venv/bin/python re/tools/game_client_oracle.py --check
cargo test --offline --test graphwar_local_player_manager --test game_client_truth --test client_connection_truth --test campaign_control_truth --test graphwar_rank_manager
```

〔观测〕Linux `0x517946` 与 Android `0x409ebc` 在客户端构造器中内联创建本机玩家管理器。四版 Mac 双架构均保留 `GraphwarLocalPlayerManager::new`，2.0.60 x86_64 `0x188c10`、arm64 `0x335c0` 接收处理器、队列、容器弱引用和可选配置。十处都在写入前把对象 `+24..+32` 预填 `0xa5`。Linux `0x51795e`、Android `0x409ec4` 及两处 Mac `0x188c71`、`0x33610` 只清前四字节。〔逐位〕每份映像构造结束时这八字节均为 `0xa5a5a5a500000000`。另核对 Rc 强计数 1、含隐式弱引用的弱计数 5、借用字 0、空 Vec 三个字和四个句柄。〔推断〕连接状态按 `Option<u32>` 复原，未连接时不解读高四字节。不能由布局唯一确定原版字段名与类型拼法。

〔观测〕`fixtures/local_player_truth.jsonl` 另用合成 Weak 环境走三张订阅表的 `FnMut` 槽。把取电脑玩家模块重定向到预填的机器人表，把关卡文件读取重定向到指定结果。实际执行哈希查找、向量扩容和删除、字符串复制及队列写入。四组共 66 步、37 条出队事件、12 次获取电脑玩家模块、6 次读取关卡，每份映像一致。Linux 另向三个方法传入错误标签，分别到达 `0x51a5e8`、`0x51a47d`、`0x51a6e0` 的失败分支。实际模块装配与套接字握手另见 §73。

〔观测〕`0x51a570` 先保存连接号，发 8 后清旧 ID。`0x519f40` 只接受本连接的玩家，先追加 ID，只有追加前为空才检查机器人和配置。首位是机器人也会占位，后到的真人不再发资料。`0x51a610` 会删除所有同 ID 项。列表清空后，再到的第一名玩家重新经过这些检查。此处机器人先到是合成输入，正式房间是否会自然出现此时序仍待实测。

〔逐位〕依次核对 59、50、52、54 的字符串和 ID，原串预留 17 字节额外容量，事件另持仅含实际长度的副本。66 的三字为 `[1, level, player_id]`，无存档时为 `Some(0)`。〔观测〕监测两个 RefCell 的借用字，前四条逐条借用队列再借用配置，先释放配置再释放队列。`0x51a408` 读档时两处都已释放，电脑玩家模块的 Rc 还在，表的借用已结束。复原端实机三条回调只捕获 Weak，独立回环可替换读档函数，无 Godot 的默认构建按无存档处理。

## 89. 循环引用构造和客户端握手

```bash
.reference/venv/bin/python re/tools/cyclic_sites.py --check
.reference/venv/bin/python re/tools/connection_option.py --check
.reference/venv/bin/python re/tools/client_connection_oracle.py --check
.reference/venv/bin/python re/tools/global_triage.py --self-check
.reference/venv/bin/python re/tools/test_global_triage.py
cargo test --offline --test client_connection_truth --test graphwar_client_connection_handler --test game_client_truth
```

〔观测〕`fixtures/cyclic_sites.tsv` 逐行记录 `Rc::new_cyclic_in` 的调用。Linux 先确认 `0x3c30c1` 引用 `0x9bac98 → 0x3c2530`，再核对 16 个 FDE 的完整直接调用集合及相对重定位槽。Android 2.0.60 的 21 个未裁剪符号落在 16 个地址，两个 ELF 各有 22 处直接调用。Mac 列记作 `调用点>特化入口:字节数`。四版双架构共核实 145 条对应关系，缺项保留横线。另有时钟、特效管理器的 Mac 类型符号，未据此补造 ELF 起点。

〔逐位〕分别从各入口执行至首次分配，两个 ELF 的 16 组大小相同，对齐均为 8。包含 24 B 的 Rc 与 RefCell 头。Mac 2.0.53、54 回放控制器分配 168 B，2.0.57、60 分配 184 B。这里仅比较分配参数，未对所有构造器执行完整初始化。〔观测〕`0x522890` 和 `0x4181e8` 各被段位、玩家、士兵、靶子、实体特效和电脑玩家六个构造器调用，分配 96 B。Android 同址的六个散列值未逐一分配给具体类型。函数管理器 `0x5236e0` 在服务端 `0x4510af` 和客户端 `0x517b9f` 各有一处调用，分配 56 B。

〔观测〕Linux 三个有项目行号的特化 `0x522070`、`0x523410`、`0x5238c0` 仍在原 F3。其余 13 个归 `L6-cyclic / spec-rc`。这批包含原先由邻居传播推断为游戏缺失候选的 `0x522890`、`0x522b50` 和由字符串推断为 Godot 胶水的 `0x523c20`。实现入口数不变。

〔观测〕另执行 Linux `0x4599f0 → 0x5224f0`、Android `0x48b048 → 0x4188dc` 及八份 Mac 的客户端连接构造器。实参依次为事件处理器、队列、模块容器、地址。地址用 32 个各不相同的字节标记，只核对复制，不发起连接。136 B 分配中本体 112 B，返回时强计数 1、含隐式弱引用的弱计数 28。遍历实际两级表核对 26 个订阅的序号、标签、Weak 和虚表。

〔逐位〕在构造器下方的临时栈分别预填 `0xa5` 和 `0x5a`。返回时本体 +0 的四字节均为零，+4 的四字节在 Linux 和 Android 保留填充图案，八份 Mac 均为 1。〔推断〕按 `Option<u32>` 表示握手结果，缺省时不读载荷。Linux `0x459962/0x459968` 写入有效标志和连接号，错误标签到 `0x459980`。

〔观测〕`fixtures/connection_option_truth.jsonl` 用无套接字的处理器，注入传输状态，分别调用真实握手、时钟、转发槽和 `disconnect`。14 步在十份映像、两种填充值下相同。传输状态变 2 后首个 tick 发 4，再次 tick 不重发。请求中的两个版本串按各自原包检查。主动断开后传输状态回到 0，握手 ID 和一次性闩锁都保持，连接号 0 仍是有效值。正常重连由 `connect` 重置闩锁，见 §27。Mac 锁调用限单线程无争用。复原端用 `WeakCaller::call_0` 调时钟，24 个转发回调直接传事件。实机统计和测试探针的边界见 §90。

## 90. 订阅捕获与机器人删除

```bash
P=.reference/venv/bin/python
$P re/tools/manager_callbacks.py --check
$P re/tools/connection_option.py --check
$P re/tools/client_connection_oracle.py --check
$P re/tools/client_function_oracle.py --check
$P re/tools/bot_callback_scan.py --check
$P re/tools/computer_player_oracle.py --check
cargo test --offline --lib client_subscriptions_follow
GW2_ORACLE_PYTHON=$PWD/$P cargo test --offline --test client_connection_truth --test computer_player_truth
```

〔观测〕[管理器回调表](../fixtures/manager_callbacks.tsv)的 46 对槽覆盖客户端 22 个初始模块中的 69 次订阅，各捕获 8 B。第 2 个模块的 26 份环境都只指回同一个连接对象（§89）。第 18 个模块 `GraphwarComputerPlayerManager` 的三个回调均经过带事件的 `WeakCaller::call`。其中 `handle_tick` 不检查事件标签，给它传标签 5 也会正常返回。Linux 的 `handle_turn_info_event` 和 `handle_entity_removed_event` 收到这个标签时，分别在 `0x479e56`、`0x47a6ac` 走显式 panic。建档入口 `0x478fc0` 的 `esi/edx/ecx/r8d/r9d` 依次传玩家号、代数、精英数、每槽个体数、复杂度上限，插入后才在 `0x4790fe` 选名字。后台返回、晚到结果与请求次序仍以 §16、§62 为准。

〔观测〕[跨平台读记录](../fixtures/bot_callback_scan.jsonl)在 Linux、Android 和四版 Mac 双架构上分别驱动 28 步。探针用固定散列种子和 18 个无任务的机器人，监视 120 B 桶首的键读取。23 次删除累计读取 223 个键，逐次按占用桶顺序读完整张表，包括删首桶、删尾桶、重复删除、找不到和空表。Linux `0x47a5f8` 比较键，`0x47a5a9` 析构后回到枚举。〔推断〕据此以 `HashMap::retain` 表达，未取得原始源码中的调用拼法。散列种子与输入由探针设定，键顺序不推广到一般对局。

〔观测〕Linux 和 Android 的空任务可用 3 表示。Mac 探针用全 1，2.0.60 的 `handle_tick` 在 x86_64 `0x190b1d` 比较低 32 位，arm64 `0x95210` 比较 64 位。此处只验证跳过空任务和析构，未在 Mac 运行真实工作线程。

复原端输出诊断由 [receive_probe.rs](../scaffold/receive_probe.rs) 在事件泵调用期间临时启用，按线程和队列弱指针隔离。入站读取与写失败时的本地断开仍在持锁时记录。实机联网和回放基础构造均检查 69 个环境的大小和顺序，诊断没有增加订阅。回放仍禁用电脑工作线程，固定调度的对拍器仍可注入启动器。探针和禁用策略都属于宿主选择。

## 91. 对局状态的七个入口与四种模式

```bash
P=.reference/venv/bin/python
$P re/tools/state_slot_oracle.py --check
$P re/tools/mode_publish.py --check
$P re/tools/state_callbacks_oracle.py --check
$P re/tools/room_cycle_oracle.py --check
cargo test --offline --test state_callbacks_truth --test gsm_c2s_e2e_truth
```

〔观测〕在 Linux、Android 及四版 Mac 双架构上运行对局状态管理器构造器。从原版订阅表取出七个闭包，经虚表 +32 驱动两种角色。[104 组输入](../fixtures/state_slot_truth.jsonl)逐项核对查模块、转移入口、状态向量和 71 条输出。Linux 七个入口收到不匹配的标签时都到达 panic 分支。新连接用 0 作反例，其余入口用 5。十份映像的查模块调用由预置的引用替代，时钟固定，遇到 `fire_functions`、`execute_results`、`setup_and_start_game` 时只记录调用。另在 Linux 真实模块表跟踪借用起止，后续转移见 §23 和 `room_cycle_oracle.py`。

- 〔观测〕`0x477140` 在准备阶段未锁房才读人数，已有 10 人时本回调静默。`0x477540` 两次取玩家表，先找最小连接号，再查该连接拥有的玩家。两次借用均在发布 14 前结束。先逐人登记待移除并发 14，再删连接。服务端同步阶段只要清理后等待表为空就调用 `0x472470`，包括原本就空。原玩家表非空且最小连接退出时，最后发 73。空结果样例中间会多出进入执行阶段的 30。
- 〔观测〕`0x476a20` 按士兵、生命、效果、位置、时钟取模块。有坐标的活士兵在 `0x476cd1` 先写死亡效果，`0x476d30` 再发 44。士兵借用结束后才可能自动发射。`0x4741a0` 检查区分大小写的 `bot_` 前缀，匹配后逐个借用附着效果管理器，`0x474312` 先发 56，`0x474328` 再写表。四名士兵的样例中，四次入队时表长依次为 0、1、2、3。
- 〔观测〕`0x4758b0` 在阶段 3 和 4 删掉待发列表中该玩家的所有项，清空即发 38。`0x473d00` 只在服务端接受字节完全相等的 `-skip`，按连接号去重。在等待函数阶段，所有连接都已投票且房名不以 `Level` 开头时调 `0x474490`。空连接表也通过全员检查，能否开局另由后续检查决定。

〔逐位〕构造时数据 +287 的胜方未决值在两份 ELF 为 3，八份 Mach-O 为 `0xff`。Mac 2.0.60 开局时 x86_64 `0x1800c7` 和 arm64 `0x86bf8..0x86bfc` 重新写入 `0xff`。+168 和断开事件 +8 的空字符串选项首字在 ELF 为 `1 << 63`，在 Mac 为全 1。上述均为进程内表示。复原端现在用 `Option<GraphwarGameResult>` 表示，诊断接口沿用 ELF 的数值，见 §118。

〔观测〕[模式发布](../fixtures/mode_publish.jsonl)覆盖坐标轴、函数、回合、时间的 4 × 2 × 2 × 6 种组合，每份映像 384 条新连接通知。Linux `0x5185a0` 的 45、46、48 分别借还一次队列，`0x462fe0` 在持有回合锁时发 47。两条独立订阅之间不规定顺序。回合设置方法在十份映像上均直接执行。坐标轴和函数设置方法直接执行于 Android 和 Mac 2.0.53、2.0.54，时间设置还覆盖 Linux 和 Mac 2.0.57、2.0.60 的 arm64。其余无独立符号的设置步骤直接写状态字节，随后仍走原版回调。Mac 外部互斥锁按无竞争情况模拟。

## 92. 位置生命与效果表的类型和遍历

```bash
P=.reference/venv/bin/python
$P re/tools/value_tables_oracle.py --check
$P re/tools/owner_sync.py --check
$P re/tools/life_team_oracle.py --check
$P re/tools/state_slot_oracle.py --check
cargo test --offline --test value_tables_truth --test graphwar_effect_manager --test life_team_truth --test owner_sync_truth
```

〔观测〕[五种表值](../fixtures/value_tables.jsonl)在 Linux、Android、四版 Mac 双架构中从空表起分别插入 33 个键，再覆盖其中 17 个。每次比较旧值和全表的有效字段。在 Mac 上按类型名查特化，逐处检查上层调用和扩容分支。Linux 和 Android 的交叉索引见 [value_sites.py](../tools/value_sites.py)。

| 值类型 | Linux 插入 | Android 插入 | Linux 扩容 | 键以外的有效字段 |
|---|---|---|---|---|
| `GraphwarTeam` | `0x43f9b0` | `0x465250` | `0x48c410` | 桶 +4 的一字节 |
| `bool` | `0x440d40` | `0x467338` | `0x48c410` | 桶 +4 的一字节 |
| `EffectType` | `0x441e30` | `0x466f14` | `0x48c410` | 桶 +4 的一字节 |
| `EffectState` | `0x441fd0` | `0x461da8` | `0x48f5c0` | 桶 +8 与 +16 的坐标、+24 的起始 tick、+28 的类型 |
| `PosDef` | `0x4435b0` | `0x4641d0` | `0x493b90` | 桶 +8、+16、+24 的坐标和半径 |

〔逐位〕两种 24 B 值都保留负零和 NaN 载荷。位置的旧值用首字 0/1 区分有无。生命与队伍的缺键值为 2。`EffectType` 和 `EffectState` 的空选项使用类型字节，ELF 取 4，Mac 取 255。只比较已定义字段，跳过填充。〔推断〕结构字段拼法据报文和使用处选取，Mac 符号能证明类型名。绘制层另有 `effect_drawer::EffectData`。

〔观测〕Windows 2.0.60 的 `GraphwarLifeData::new`（VA `0x18011ab60`）依次取两份散列种子。在独立设定两张表成员的条件下，`0x18011ac30`、`0x18011aa40`、`GraphwarPlanePosData::get_position`（`0x1800d9ac0`）各检查 111 次读数。`0x18011ab20` 和 `0x1800d9bb0` 返回的 40 B 迭代器已核对游标、首组占用位和剩余长度。八份 Mac 符号将两者区分为 `Keys<u32, bool>` 和 `Iter<u32, PosDef>`。管理器在锁内取键并收集为向量，顺序与各自的桶一致。Linux `0x453cf1` 和 Android `0x496da0` 直接调用生命表收集器 `0x3be330`、`0x3b381c`。Android `0x496d0c` 的该构建按 `x0=输出、x1=ArcInner` 调用。

〔观测〕对原版模块表登记 `GraphwarTickHandler`，通过 `GraphwarEffectManager::new` 实际注册的虚表 +32 调 12 次。事件标签轮换为 0、5、71，载荷取 `u32::MAX - now`。这是对回调体的直接试验，事件泵只派发订阅的 0。非空表各读一次时钟对象 +64，最后的空表未读该字。队列始终为空。Linux `0x519e6c..0x519e75` 将开始时间按 u32 回绕加 3600，严格大于当前时钟的记录才保留。删除直接更新桶和计数。〔推断〕复原采用 `retain` 表达这个单趟过程，源码调用拼法未知。

〔观测〕每份 ELF 的扩容由真实插入触发。Linux 三个扩容入口实测调用 15、5、5 次。八份 Mac 中前三种类型也都共享同一个扩容入口。Linux 台账以 `L6-value` 标记 5 个插入、3 个扩容和 1 个收集入口，原先有 2 个邻居传播候选、4 个区域推断的绑定入口和 3 个未知入口。九项均为容器特化，项目实现入口总数不变。

## 93. 服务端连接表与逐流取时

〔观测〕[连接表调用点](../tools/server_table_sites.py)核对 Linux 直接调用和 GOT，Android 对照 `BL`，四版 macOS 的两种架构分别查带类型的符号和父调用。`GraphwarServerConnectionHandler::tick` 在 2.0.60 的入口为 Linux `0x45b020`、Android `0x48c644`、Mac x86-64 `0x53420`、Mac arm64 `0xf5c58`。三张映射和一个集合涉及 4 个插入、4 个扩容、3 个移除入口，记作 `L6-socket`。其中 `u32 → u32` 还用于生命、段位和归属数据。11 个 Linux 起点中先前 3 条是按邻居传播的待查线索，6 条未知，2 条归在引擎桥接。它们属于标准库特化，未增加业务实现入口。

| 用途 | 键和值 | Linux 插入 | Linux 扩容 | Linux 移除 |
|---|---|---|---|---|
| 地址索引 | `u32 → IpAddr` | `0x43f390` | `0x4929d0` | `0x486270` |
| 连接 | `u32 → ConnectionInfo` | `0x440b50` | `0x48ef80` | `0x4864d0` |
| 最近收包时刻 | `u32 → u32` | `0x442330` | `0x4935d0` | `0x486bc0` |
| 封禁地址 | `IpAddr → ()` | `0x43f550` | `0x48c9d0` | 此路径只清空集合 |

〔观测〕[原版执行器](../tools/server_tick_oracle.py)运行 Linux 线程入口、事件泵和流读写。监听和字节流由脚本提供。`0x45b0f0` 在设非阻塞之前取得 ID，`0x45b1a0` 向封禁模块写 IP，`0x45b1e6` 向连接表写 `ConnectionInfo`。后一次调用时仍持有封禁模块的 `Rc`，可变借用已释放。连接桶共 40 B，+0 是 ID，+4 是完整地址，+36 是文件描述符。IPv6 的两个附加字段用非零值验证传递。〔未知〕Rust 原字段拼写与声明顺序。

〔观测〕每次处理一条连接，`0x45b3a1` 取时钟句柄，`0x45b3ed` 读刻数，值在该流的所有完整帧间保持。`0x45b480` 和 `0x45b4fd` 分别把完整帧和读错生成的移除事件交给 `0x3dee00`。两处传同一流和管理器 +104、+112 的引用。只有前者返回后在 `0x45b48f` 刷新最近收包时刻。每条流读完释放句柄。`0x45b541` 重取时钟，即使当前没有连接。扫描条件为连接数大于一或开启单连接检查，过期判据为 `now > last.wrapping_add(600)`。

〔逐位〕[六条记录](../fixtures/server_tick.jsonl)的前五条控制时钟，在每次窥读两字节帧头时推进。按散列表实际访问顺序比较，两个种子的读数一致。起点 5、8 的两条连接分别直接回复 6、7 和 9、10，收包表仍为 5、8。第二轮起点 17、20，末读数 618，只移除第一条。剩余一条在未开启单连接检查时收到半帧不刷新，下一次 EOF 移除。第六条保留原版格式化后的五行日志，逐字节比较 UTC 时间字段之后的部分。默认分支打印 `Discriminant(n)`，版本不兼容在源码行号 155 后直接换行。

〔观测〕复原端上行入口直接接收流和共享对象引用，`TickReply` 写失败不另排断线。Rust 测试按原版安装顺序核对服务端前 20 个管理器的 79 个订阅，每个闭包环境 8 B，含连接处理器的 43 项。另 9 个房间信息回调单独计算。[服务线程辅助](../scaffold/server_scope.rs)仅为可复现随机流和统计提供作用域。〔未知〕真实系统调度间隔，不能由受控窥读时钟反推网络延迟。

```bash
for name in server_tick_oracle server_connection_oracle subscriber_slots server_lifetime_oracle client_remote_dispatch_oracle id_maker_oracle campaign_open_oracle campaign_cycle_oracle; do
    .reference/venv/bin/python "tools/$name.py" --check
done
.reference/venv/bin/python re/tools/global_triage.py --denom-outside --check-ledger
cargo test --offline --lib server_connection_slots_capture_one_weak_each
cargo test --offline --test server_connection_truth --test client_remote_dispatch_truth --test campaign_open_truth --test campaign_cycle_truth
```

## 94. 相册调用和根节点析构

### 94.1. 截图、片段和摘要

〔观测〕Linux 2.0.60 的根节点在 `0x3b0830` 接按钮、`0x3a5760` 逐帧处理。`get_media_storage_path` 读取一次系统名，iOS 使用全局化的 `user://graphwar_media/`。文件写完并记录返回值后又独立读取两次系统名，先比较 `iOS`，再比较 `Android`。命中时通过 `0x3acb00` 递归找 Control，找到才传完整路径到 `0x39fe10`。节点缺失时继续收尾。日志行号均为原版 `graphwar_root_node.rs`。

| 命令 | 日志行 | iOS 查找 | Android 查找 | 方法 |
|---|---:|---|---|---|
| `save_screenshot` | 939 | `0x3a8e31` | `0x3a8f5a` | `publish_image_to_album` |
| `save_clip` | 1096 | `0x3a824c` | `0x3a833d` | `publish_video_to_album` |
| `save_summary` | 1022 | `0x3a8bdb` | `0x3a8d06` | `publish_video_to_album` |

〔观测〕[24 条原版执行](../fixtures/album_truth.jsonl)使用替代的时钟、Godot、编码器和文件系统。每条命令覆盖两种系统名、成功、错误码 13、缺节点、大小写，以及人造的连续系统名变化。最后一组在一轮中依次调用两个节点，证明两次比较相互独立。即使保存返回错误也会先尝试发布，再显示错误。原版视频分支在发布后释放写入器。Android `0x39c8a0` 和八份 macOS 架构样本的根节点 `process` 均有 3 次目录调用、6 次 Control 查找、各 2 次加帧、写视频与写入器 Option 析构。移动脚本和公开插件接口见[移动端 §9](19-android.md#9-移动平台相册桥与版本线索)。

〔观测〕当时复原端 Linux 窗口检查 45 项，临时构建分别模拟 iOS 与 Android 时各 48 项，实际解码片段 5 帧、摘要 90 帧。两份回收脚本收到路径后都能调用根节点的日志方法。此处仅验证最终结果。补查入队和执行时序见 §96。真实插件由测试对象替代。原版在查找后已从 `0x47fb90` 返回。早期复原端延长 `base_mut` 借用以支持重入。查明日志走线程本地槽后曾取消该借用，见 §95。后续[查找范围对照](#367-相册节点的查找范围)恢复了仅覆盖查找的短借用。〔未知〕真机发布结果。

### 94.2. 写入器字段与引用计数

〔观测〕Linux 根节点虚表 `0x951128` 记录析构 `0x3ba4c0`、大小 `0x1708` 与对齐 8。另有两份同形实例。三处都按根对象 `+0xc8` 传入写入器，第一字为 `1 << 63` 时略过。存在时先传字段 `+0x40`、`+0x58` 给两个编码器清理入口，再依次释放 `+0x00`、`+0x18` 的字节缓冲。`0x3b1b35` 等处复制长度为 `0x1500`。结合 §59 合成帧与 `0x4f0bb0` 写入，可定位 Annex-B、YUV、编码器及尾部的时间和尺寸字段。当前 Linux x86-64 调试构建的 DWARF 显示 `GraphwarVideoWriter` 大小 `0x1500`，字段偏移与该样本一致。Rust 字段声明按释放顺序排列，未强设内存布局。

| Linux 根析构 → 写入器 Option | Android 根析构 → 写入器 Option |
|---|---|
| `0x3ba4c0 → 0x3b7860` | `0x395550 → 0x393c88` |
| `0x419fa0 → 0x418bf0` | `0x3af898 → 0x3ad2f4` |
| `0x4db3c0 → 0x4d9c90` | `0x4d7f34 → 0x4d679c` |

〔观测〕以三组 Linux 入口、两种写入器状态和两档强引用计数做 12 次执行。真实析构执行到每个释放边界，模拟最后的外部资源回收。13 个 Rc 槽各减一次，原计数为 2 时不走 `drop_slow`。原计数为 1 时最后一项以尾跳转释放，单看 call 会漏。Android 三组入口与 Mac 八份切片的调用次序相符。〔推断〕按 Mac 类型顺序，第 13 个为 `Rc<RefCell<GraphwarLogger>>`，Linux 槽 `+0x16b0`。完整映射见[核查脚本](../tools/media_drop_sites.py)。

〔观测〕`L6-media` 在 Linux 全局台账登记 6 个析构入口、12 个 Rc 特化入口和 9 个 FDE 内切段。7 段从指令中间开始，另两段落在 `jne` 与 `nop`。`0x5268d0` 仅有两个内部切段入表，不另加起点。旧的两条邻居传播候选 `0x3b7860`、`0x525f60` 分别是写入器清理和后端强引用清理。实现入口计数不变。

```bash
P=$PWD/.reference/venv/bin/python
"$P" re/tools/album_oracle.py --check
"$P" re/tools/media_drop_sites.py --check
"$P" re/tools/video_writer_oracle.py --check
python3 re/tools/album_plugins.py --check
python3 re/tools/album_scene.py
bash client/tools/media_capture_check.sh
cargo test --offline --test media_capture_truth
```

## 95. 调试日志和线程本地槽

### 95.1. 监听与逐帧读取

〔观测〕Linux 2.0.60 根节点在 `0x3a27d0` 建日志器，在 `0x3a2ea8` 写入 `Root node ready`，在普通帧末 `0x3a8a10..0x3a8a33` 处理请求。默认监听所有 IPv4 接口的 TCP 46868。首选监听失败后再试 `0.0.0.0:0`。显式传入 `--logger-port 0` 也会请求系统分配端口。未见请求鉴权。截图等日志可能包含本机路径。能否从其他设备访问还取决于网络和防火墙。崩溃报告另走 [§60](#60-启动参数与崩溃报告)。

| 原版入口 | Linux x86_64 | Android arm64 | 观测 |
|---|---|---|---|
| `GraphwarLogger::new` | `0x44dd60` | `0x45bce0` | 前三字是空 Vec，后接 tiny_http 服务 |
| `log` | `0x44dcf0` | `0x45bc5c` | 尾部追加三字长元素，保留原文 |
| `process` | `0x44e390` | `0x45c208` | 逐条 try_recv，发送失败继续，取请求失败结束本轮 |

〔逐位〕[原版指令执行记录](../fixtures/logger_truth.jsonl)中，前六条替代解析、收集与监听，保留地址格式化和重试分支。随后七条替代收发，保留 Vec 增长、URL 比较、响应构造和拼接。两架构的地址、状态码、正文、Content-Type、保留的日志和调用次数相同。只有精确的 `/log` 返回 200，每条消息后追加 LF，重复读取保留旧行。其余样本返回 400 和空正文。〔推断〕复原端用 `Vec<String>`。Android 扩容目标的 `OsString` 名称可能来自等布局实例合并，原始泛型尚未确定。

〔观测〕在独立网络命名空间分别加载原版和复原端 Linux 库，Godot 4.7.2 用临时用户目录启动。默认端口和显式 46721 各跑一次，每次六个请求。GET 与 POST 都能取得相同内容。大小写变化、尾斜杠和查询串均返回 400。两端比较状态、类型、正文长度与实际字节数的关系，正文仅归一化 UTC 时间戳。没有对外提供测试服务。〔未知〕其他方法、超大响应、两个端口都绑定失败后的完整错误路径。

### 95.2. 脚本调用与实例字段

〔观测〕Linux 类注册 `0x3b7328` 的两个入口 `0x3b6340 → 0x422790`、`0x3b6010 → 0x42b180` 均复制对象句柄，然后在 `0x42298f`、`0x42b396` 调 `0x3b6b20`。类表给出实例方法 `log(message: String)`。线程本地键 `0x955d98` 在 `0x3a2854..0x3a2868` 收到一份强引用。Mac 2.0.60 的 v0 符号同时给出 `LocalKey<RefCell<Option<Rc<RefCell<GraphwarLogger>>>>>` 以及 `log_global`、`set_global_logger` 两个闭包的路径。x86_64 对应 `0x3e7f0`、`0x3e940`，arm64 对应 `0x381f4`、`0x3833c`。Mac 2.0.53 x86_64 的独立 `GraphwarRootNode::log` 在 `0x145e5c` 读取实例字段，不能把旧版实现套到目标版本。

〔观测〕Linux `0x3b6b20` 和 `0x3b6c70` 仅替换时钟和线程本地访问器。空槽、外层写借用、内层读写借用时跳过消息。外层已有读借用时仍可追加。替换槽释放旧引用。脚本消息只带时间戳，实例日志另带文件和行号。另八条按钮记录覆盖截图、摘要、片段和解锁的权限分支，权限接口返回固定值。没有发起购买。

〔观测〕双实例实测中，创建第二个根节点后，通过第一个节点调用 `log` 的消息不再出现在第一个端口。释放第二个节点后仍然如此。第一个节点的权限回调仍写回第一个端口。复原端检查接口 `log_take` 只移动检查游标。〔推断〕用 `#[func(gd_self)]` 复现无根节点借用的入口，原版宏写法未知。两条 LocalKey 特化在全局表保留标准库归类。新增的是 `log` 和 `process` 两个无项目行号的实现入口，Linux 合计 500 个（426 + 72 + 2）。这两处原先归入绑定胶水，待查线索仍为 372 条。

在已部署扩展的 Linux 工作区复跑，命令中的 `unshare` 仅启用回环接口。

```bash
.reference/venv/bin/python re/tools/logger_oracle.py --check
.reference/venv/bin/python re/tools/macos_symbols.py --find '::with::<graphwarrust::graphwar_logger::'
unshare --user --map-root-user --net sh -c 'ip link set lo up && python3 re/tools/logger_scene.py --check'
unshare --user --map-root-user --net sh -c 'ip link set lo up && cargo test --offline --test logger_truth && cargo test --offline --lib graphwar_logger'
```

## 96. 公开方法与平台回调

### 96.1. Godot 类表与原版注册函数

〔观测〕在仅有回环接口的独立网络内，分别用 Godot 4.7.2 加载空工程、原版 Linux 2.0.60 的 PCK 和扩展、当前复原端。扣除空工程已有的类，取各类自己声明的成员，去掉运行时分配的 ID。原版有 12 个类、25 个方法、两个属性，无自定义信号。[类表与场景记录](../fixtures/classdb_truth.jsonl)包括基类、是否能实例化、常量、参数名、参数类型、默认值、标志和返回类型。

〔观测〕`re/tools/classdb_scene.py` 另查实际入树实例的 `is_processing()`。`processing` 一行按类记录 [关闭数，开启数]，包括 283 个 `GraphwarButton` 和单独入树的一份 `GraphwarLongPressAnimation`。12 类中只有 `GraphwarAdSwitch` 未启用。`AxisDrawer` 的 Linux 虚回调 `0x4e01f0 → 0x42f010` 在成功借用后检查借用标记，`0x42f06e` 即归还，未调用重绘。故空回调仍有可见的调度状态。类表中公开方法签名相同，不能证明实际启用了哪些虚回调。

〔观测〕从 `1f03ca4` 的绑定出发，9 个同名方法存在下列差异。按实测修订后，25 个方法和两个属性的上述字段都匹配。类表比较不验证整个方法体。此时的开发构建另有 17 个类，在 12 个原版类上另有 489 个方法、9 个信号、16 个属性。额外成员单列，不能计入原版实现。玩家构建的分离与验证见[§101](#101-玩家构建与屏表)。

| 目标类 | 修订后的公开接口 |
|---|---|
| GraphwarFunctionInput | `on_text_change` 和 `on_text_submitted` 的参数名均为 `text`。`force_update_cb` 无返回值 |
| GraphwarSetupControl | `on_text_change` 的参数名为 `text` |
| PlayerShowcase | `on_text_change` 无返回值。调用后单独读取档案计数 |
| GraphwarRootNode | `purchase_confirmed` 与 `purchase_denied` 均无返回值 |
| GraphwarAdSwitch | 两个 getter 的标志均为 1。复原端用可变接收者 |

〔观测〕[注册与派发记录](../fixtures/classdb_bindings.tsv)从 ELF FDE 读取类名、方法名、长度和调用目标。在原版指令中运行 9 个注册函数，替代引擎的名称驻留、属性构造、接收与清理。逐个核对 25 组方法名和参数名，确认 `GraphwarButton` 的 `input_text` 与 `long_press_input_text` 的读写方法名。从两个函数指针槽各取出 25 个入口，另取 42 个虚方法相关入口。92 个入口逐一执行到第一层类型派发，核对类名与方法名。包含默认虚方法和重复的 `ready` 包装，不能按入口数推算手写覆盖数。

〔观测〕全局表 `L6-classdb` 标记上述 92 处、7 个注册器、11 个占位实例报错函数及 1 个内部分段。另两个注册器 `0x5005b0` 和 `0x500810` 保留 [C-23](CONFLICTS.md) 的历史归类。报错函数须同时有类路径、占位实例消息和 panic 调用槽。`button_up` 的 varcall 指向 `0x4efc80`，FDE 截止 `0x4efd70`。`0x4efc81` 紧随 `push rbx`。这 111 个起点原有 82 个已在绑定类，另 27 个来自字符串候选，2 个来自未知。剩余 Linux 候选 345 条，按区域、邻居、字符串分别为 165、171、9。实现入口仍为 500。

### 96.2. 广告控件和平台取值

〔逐位〕[十组原版返回值](../fixtures/ad_switch_truth.jsonl)从 `are_ads_enabled` 的字符串引用和调用指令定位 ptrcall 派发体。对两种字段值分别执行到结果字节写入，替代 GdCell 借用与释放，检查紧随其后的哨兵未变。另直接读取 38 字节常量。表中 Windows 用 RVA，Mac 用各架构的映像地址。未运行广告 SDK。

| 2.0.60 | 派发体 | 写返回值 | 字段 0 | 字段 1 | 单元 ID 字面量 |
|---|---|---|---|---|---|
| Linux x86_64 | `0x422ab0` | `0x422b26` | false | false | `0x1c43ff` |
| Windows x86_64 | `0xa54a0` | `0xa552a` | false | false | `0x14c95a8` |
| Mac x86_64 | `0xf2520` | `0xf259f` | false | false | `0x5fe6f7` |
| Mac arm64 | `0x3b1dc` | `0x3b244` | false | false | `0x52fb08` |
| Android arm64 | `0x377cf4` | `0x377d88` | true | false | `0x19dd6c` |

〔观测〕桌面端四个字面量相同，Android 另有取值。Linux 的 varcall 在 `0x42ba2a` 写 0，经 `0x42ba39` 转成 Variant。确认和拒绝回调分别在 `0x3aff26` 和 `0x3afb8e` 写开关的 `+0x18`。〔推断〕字段名 `owned`。〔未知〕iOS 的 getter、原始条件编译表达式与真实商店交互。

### 96.3. 实例字段和延后调用

〔观测〕原版 `Ad_holder` 是父控件，`GraphwarAdSwitch` 是它的子控件。根节点的 `+0x58` 和 `+0x70` 分别检查两份引用是否存在。切屏函数 `0x3af850` 的第 4 参数在 `0x3b420d..0x3b4257` 收到标记和对象的两个字。`0x3af875` 取得 `+8` 的句柄，`0x3af9dc` 与 `0x3afa93` 检查标记。〔推断〕形状对应 `Option<Gd<Control>>`。原版类表不导出字段 `owned` 和 `ads_slot`，已移除早期检查用的写属性。

〔观测〕原版与复原端各用独立临时档案，挂树前换成只记调用的父控件脚本，注入模拟回调。拒绝时只显示 `SkinBlock`，等待时只显示 `PendingBlock`，确认时两块都隐藏。确认调用返回时没有收到销毁通知，到下一帧已收到一次。两端都经实际按钮从菜单进入第一关，进入对局销毁一次，显示退出确认框无新增，离开对局创建一次。26 项观测还含输入、提交和名字变更的返回值。未请求购买。

〔观测〕同一入口 `0x39fe10` 也服务于 §94 的相册分支。`0x39fe97`、`0x39ff43`、`0x3a000c` 都指向 `0x1bd8b7` 的 `call_deferred`。相册夹具的 `call` 记录入队时刻。之前直接调用脚本的复原端能通过只查最终路径的测试。改为延后调用后，新增检查在模拟相册收到路径时读取回放控件与结果标签。截图、片段和摘要的控件均已恢复，标签均含正确路径。Linux 桌面 45 项，模拟 Android、iOS 各 51 项。〔未知〕真机交付结果。

```bash
.reference/venv/bin/python re/tools/classdb_sites.py --check
.reference/venv/bin/python re/tools/ad_switch_oracle.py --check
.reference/venv/bin/python re/tools/album_oracle.py --check
unshare --user --map-root-user --net sh -c 'ip link set lo up && python3 re/tools/classdb_scene.py --check'
unshare --user --map-root-user --net sh -c 'ip link set lo up && bash client/tools/media_capture_check.sh && python3 re/tools/album_scene.py'
```

## 97. 房间模板和贴图加载器

### 97.1. 构造和引用寿命

〔观测〕Linux 2.0.60 的 `0x4211da` 经 `0x9bb750` 调用 `GraphwarSetupControl::init`（`0x4cf440..0x4cf664`）。与 Android `0x4cccd8`、Windows `0x1800da760` 一样，它在挂树前按顺序加载 `team1_entry.tscn`、`team2_entry.tscn`。相对返回对象，`Base<Control>` 在 +0x158，两队行表在 +0x170、+0x1a0，模板在 +0x1d0、+0x1e0。复原端把每次建行时的路径加载改为借用控制器持有的模板。根节点另在 Linux `0x3a2984` 调 `GraphwarTextureLoader::new`（`0x4c9190..0x4cf2b2`）。旧的 `0x4d3180` 归属猜测撤回，该函数负责准备页列表更新。

〔观测〕使用同一版 Godot 4.7.2，原版加载正版 PCK，复原端加载本地提取的资源。通过 ClassDB 分别创建、再创建、释放第一个、释放第二个、再等一帧。含创建前共 6 个时点，两端缓存对象数与引用计数均一致。准备页有 2 个模板，根节点每份持有 119 个贴图引用，涵盖 118 个不同对象。第二个根节点让 `no_hat` 多两个引用，其余对象各多一个。两个节点均释放后缓存归零。另经实际菜单进房核对 21 个玩家和房主采样点、9 个标题。

### 97.2. 表与查询

〔逐位〕`fixtures/resource_truth.jsonl` 首行记录准备页模板和尾部 9 字节，其余逐次记录 `load` 的路径、桶内实际键与字段偏移。运行 Linux、Android、Windows 2.0.60 和 macOS 2.0.53、54、57、60 的双架构代码，11 份输出相同。保留原哈希、插入和扩容，替换 Godot 句柄、系统内存和随机源等环境边界。每次加载发放唯一的双字标记，再从返回对象反查。Linux 和 Android 另以 `u64::MAX` 起始种子核过进位。偏移相对加载器本体。

| 偏移 | macOS 两架构保留的键类型或直接字段用途 | 数量 |
|---|---|---|
| 0x000、0x030、0x060、0x090 | `AxisMode`、`FunctionMode`、`TurnMode`、`TimeMode` | 4、2、2、6 |
| 0x0c0、0x0f0、0x120 | `ViewFunctionMode`、`bool` 显名、`bool` 静音 | 2、2、2 |
| 0x150、0x180、0x1b0 | `String` 皮肤、脸、帽子 | 23、17、28 |
| 0x1e0、0x210 | `u32` 段位、`ChatTextures` | 22、3 |
| 0x240、0x250、0x260、0x270 | 播放、暂停、锁定、解锁 | 各 1 |
| 0x280、0x290 | 空段位 `res://hats//no_hat.svg`、平局 `res://empty_set.svg` | 各 1 |

〔观测〕12 表合计 113 项，含 68 个字符串键与 45 个其他键。聊天表最后加载。`PlayerShowcase` 的 Linux `0x4e5791`、`0x4e5956`、`0x4e5b08` 从 `Rc` 分配起点加 0x168、0x198、0x1c8 读 `ctrl`。减去两个引用计数和借用标志共 0x18，得到上表三处起点。相同的三个数在 Android 三个外观查询中是从本体读 `items`，各表内偏移 0x18。哈希种子在各表内 +0x20 和 +0x28。

〔观测〕Windows COFF 留下 `new`（`0x1801791e0`）和 17 个查询方法，后者共执行 295 次。外观名按字节匹配，段位按值传递，7 个模式和布尔键传地址。上述 11 个返回可空句柄。`get_chat_texture`（`0x180178610`）按值收三态键，命中直接克隆，空表对照在 `0x1801786e5` 调 `unwrap_failed`。其余 5 个直接读取 6 个字段，锁定方法用布尔值二选一。Android 和 4 份 Mac ARM 切片各用 72 个字符串查询三张外观表，每轮 216 次。命中时以返回标记替代引擎克隆，未模拟真实引用计数变化。〔推断〕复原枚举的变体拼写。〔未知〕缺损资源包在原版引擎中的完整错误表现。复原端保留无素材测试用的可空直接字段和宿主缺键保护，未声称 Rust 对象逐字节同布局。

〔观测〕Linux 全局表新增上述两个无项目行号的实现入口。该批统计为 426 个 F1、74 个无行号入口和 2 个切段入口，共 502 个代表。七条剩余游戏字符串线索仍需核对。Windows 的方法数不计入 Linux 入口数。

```bash
.reference/venv/bin/python re/tools/resource_oracle.py --check
.reference/venv/bin/python re/tools/macos_resource_check.py --history --check
.reference/venv/bin/python re/tools/windows_resource_check.py --check
cargo test --offline --test graphwar_texture_loader
unshare --user --map-root-user --net sh -ec 'ip link set lo up
python3 re/tools/resource_scene.py --check
python3 re/tools/setup_room_live.py --check'
```

## 98. 线程随机流和重开

〔观测〕Linux 的 `0x47f400` 取得线程随机源再取一个字，配色处连续三次调用位于 `0x464f2b/3b/4d`。`0x47f700` 从已有缓冲取两个字，在 `0x47f72a` 附近分流处理最后一个单字。两处都能调用 `0x751610` 生成四块，或转入 `0x750270` 换种。初始化与缓冲偏移见[随机源 §2](12-rng.md#2-chacha-线程流的初始化与换种)。只接管系统熵、线程存储和运行库注册，随机源的初始化、短读处理、取字及换种均执行原版指令。

〔逐位〕[原版四组输出](../fixtures/random_stream_truth.jsonl)用两段合成输入，完整读取与每次至多 7 字节各跑两条路径。先取 8,191 个 `u64`，随后分别整齐用完 64 KiB，或先取一字再跨换种取一对。逐次核对索引、块计数器和字节预算。复原侧用 `rand_chacha::ChaCha12Core` 和 `ReseedingRng` 对照抽样字和全程 FNV-1a 64 位指纹。逐位结论限于记录字段，指纹不替代全量逐字节比较。

〔观测，复原端回归〕隔离网络内开四个本地服务端，各接入房主和客人，开局后投票 `-skip`。比对两端收到的 `AddObstacle` 位置与半径位型。显式全零种子的两房首局相同，重开结果也相同，同一房内两局不同。使用默认配置的两房各轮地形不同。这个测试针对默认值误用全零数组和重开丢掉原流的回归。〔未知〕未对原版与复原端整局同步注入所有线程熵、哈希键、时钟和调度。

〔观测〕`0x47f700` 的 FDE 止于 `0x47f805`，下一个函数 `0x47f810` 在 `0x47f821` 只取 10 字节 `IsPoisoned`。旧台账跨过 FDE 并多读字符串，误将随机源当成游戏业务。`L6-rng` 用调用槽、FDE 与执行结果将两个起点归入第三方。Linux 实现入口仍为 502，本轮候选剩 341（区域 164、邻居 171、字符串 6）。

```bash
.reference/venv/bin/python re/tools/random_stream_oracle.py --check
cargo test --offline --test random_stream_truth
cargo test --offline --features gdext-bindings --test wave4_slice3a_truth live_server_default_and_explicit_zero_seed_have_distinct_lifetimes
.reference/venv/bin/python re/tools/global_triage.py --denom-outside --check-ledger
```

## 99. 网络诊断与格式化入口

〔观测〕Linux 上行 `0x3dee00` 和下行 `0x3e2830` 把无法处理的枚举写成 `Discriminant(n)`。两处都把 `0x47f4d0` 交给格式化器，内层 `0x95a0e8 → 0x461ca0` 打印有符号整数。下行另外在 `0x3e3a34` 取 `0x3e7880` 格式化断线原因。在 `0x906630` 入口复制仍然有效的时间、已格式化消息和回调地址，再交给原版 `0x91ded0` 生成整行。这里只替换时钟、标准输出、合成事件析构和状态管理器访问。

〔逐位〕[95 条原版记录](../fixtures/remote_output_truth.jsonl)包括上行 49 和下行 33 个默认分支输入，另各有 3 个 `GameInfo` 内存编码。最后 7 条是断线原因。固定 UTC，对比整个输出行，包括行号、引号、空字符、换行转义和行尾 LF。原版在切成断开状态后打印，再把原因写入管理器。复原端在连接处理器的临时宿主和回放持有的宿主上都连接输出。离线探针仍可单独保留结构化记录。

〔观测〕在仅有回环接口的网络中用同一 Godot 运行时加载两份库。四个临时房间都从界面点击按地址加入。两种不适用的下行事件分别打印 1 和 8，随后收到带不同原因的断线事件。两边弹窗的标签内容和去掉时间差异的三行输出一致。`None` 显示默认提示，`Some("")` 标签为空。另在两边菜单载入各自临时目录的五事件合成回放，两条诊断也相同。每次都在独立 `/log` 里验证了脚本写入的标记和上述诊断的缺席。〔未知〕没有由这些样本推断其他日志来源的可见性。

〔观测〕[诊断入口校验](../tools/diagnostic_sites.py)以返回 40 字节的完整函数和对应的 Display 表核出 57 张错误接口表。执行其中 263 个简单槽，167 个不同起点，按当前直接调用、RIP 和重定位索引排除另有用途的 `0x4dc190`、`0x882710` 和 `0x882770`。`0x957840` 和 `0x95e1e0` 的类型标识逐字节一致，三个变体的 Debug 和 Display 均吻合 `BorrowStateErr`。〔推断〕接口方法名按槽位给出。不能由短返回指令确定唯一源码类型或判定是否手写覆盖。复杂的错误来源链未归类。

〔观测〕原 Android 探针会主动停在 `0x4452d0`、`0x445528`、`0x446530` 读取报错参数。加入指令预算检查后，这些预期停点曾被判成超限。现在每次调用只允许显式指定的停点，必须实际命中回调，返回后移除。用三条 ARM64 指令独立检查预算耗尽、停点泄漏与意外中断。复跑 82 条词元、109 条偏移、1,049 条递归打印及 150 条数学函数记录，旧夹具不变。

〔观测〕Linux `0x47ffb0` 与 Android `0x3c10fc` 格式化函数词元。四版 Mac 双架构的具名 `<&FunctionToken as Debug>::fmt` 分别执行全部 20 个分支。〔逐位〕传给下一层的 160 个标签与 Linux 对应标签一致，`CONST` 传递词元内偏移 8 的载荷引用。Mac 对比止于格式化调用边界。以上 164 个入口和 4 个格式化入口记入 `L6-diagnostic`。本轮 Linux 实现入口仍为 502，候选剩 335（区域 161、邻居 171、字符串 3）。

```bash
.reference/venv/bin/python re/tools/remote_dispatch_audit.py --check
.reference/venv/bin/python re/tools/remote_output_oracle.py --check
.reference/venv/bin/python re/tools/test_crossarch_stops.py
.reference/venv/bin/python re/tools/math_function_oracle.py --check
.reference/venv/bin/python re/tools/function_token_oracle.py --check
.reference/venv/bin/python re/tools/diagnostic_sites.py --check --history
cargo test --offline --test remote_output_truth
unshare --user --map-root-user --net bash -ec 'ip link set lo up && python3 re/tools/remote_output_scene.py --check'
```

## 100. 目录取址和启动参数

〔观测〕在仅有回环接口的网络命名空间内，分别从 Linux 发行版和复原端的桌面主菜单进入 Battle。无参数、分隔符前传参、端口参数重复、地址无效四种启动方式均向不转发的本机代理发出 `CONNECT graphwar.com:443 HTTP/1.1`。分隔符后传入有效地址（分离、等号、下划线别名）均直达本机 Broker。七组的 LAN 端口都经历空闲、绑定和退出后释放。另测 `-h`、`--help`、`-V`、`--version`。未访问公共目录或外部房间。

〔逐位〕原版和复原端在相同 Godot 工程中发出的 Linux `VersionInfo` 首帧均为 55 字节。〔观测〕两边各读十个 Global 房间列表状态。只给首个长度字节不建行，补完才出现。按地址更新名称、人数、锁标，加入 IPv6 房间，重复点击保留原行，切到 Local 再返回时重建行。随后依次发送 `GameRemoved`、已开局、重新进入 Setup 和断线，列表最终为空。比较前按房名排序，未验原始行顺序。无头模式下复原端默认禁用自动取址，代理用例显式指定原版 URL。复原端另以本机 HTTP 目录返回带空白的有效地址，重现直连的十个状态。

〔逐位〕`broker_output_oracle.py` 将 15 份连接和取址输入交给 Linux `0x437ce0` 与 Android `0x48e130`。替代传输、时钟和输出等边界，执行原版格式化，固定 UTC 后两侧标准输出整行相同。取址函数在 Linux `0x4581d0..0x4585d8`，返回地址的前两字节为 0 或 1 时，传给建连的 32 字节与返回槽相同。判别值 2 结束线程。〔观测〕连接关闭和目录请求失败在两边场景分别印出源码行 62 和 83，复原端本地目录另触发行 73、78。忽略时钟的控制台文本见[网络文档的 Global Broker 小节](09-network.md#42-global-broker-graphwar_server_broker_handler--server_broker_request_connection)。这些输出未出现在 `/log`。

〔逐位〕Linux 两轮调用中保留 23 组的第一轮原始参数字段或错误类别。用相同的 `Vec<String>` 输入 Android `0x3a1854`、Windows `0x1801cb910`、macOS x86_64 `0x119e60` 和 arm64 `0x15e46c`。八组成功的字符串内容、可选值和端口以及十五组错误类别字节均一致。只比较初始化字段，macOS 的字符串缺省标记与错误标记分别为 `u64::MAX` 和 `u64::MAX-1`，其余三端分别为 `1<<63` 和 `(1<<63)+1`。显式传入空串仍保留长度零。未据此推断各平台的系统参数采集或终端输出。

〔观测〕Linux `0x3aab20`、`0x3c1100`、`0x3bb8b0`、`0x3c0d00` 依次执行解析、建命令、追加参数、取匹配结果，各 41 次。五次帮助或版本请求提前退出，其余十八组走第二轮，成功取字段 `0x3bd640` 共 16 次。另在 Linux 与 Android 的 `reqwest::blocking::get` 替代客户端构建与发送，执行中间的 URL 和请求构造，核对正常、无效 URL、构建失败三条路径。Linux、Android、Windows 对 72 组 UTF-8 输入的 `trim_matches` 起始偏移及内容相同，覆盖全部 25 个 Unicode White_Space 字符和零宽空格等反例。

〔推断〕按五个映像的证据，将 Linux 三个 clap 入口、两个 reqwest 入口和一个标准库入口列入 `L6-startup`，四个来自候选，两个来自未知。手写实现入口计数不变。`0x4581d0` 仍保留为字符串线索，函数名 `get_global_server_address` 按用途暂定。〔未知〕公共 Broker 此刻是否可达、实际公网列表内容及其顺序。

```bash
.reference/venv/bin/python re/tools/root_args_oracle.py --check
.reference/venv/bin/python re/tools/startup_sites.py --check
.reference/venv/bin/python re/tools/broker_output_oracle.py --check
cargo test --offline --test root_args_truth
cargo test --offline --lib graphwar_server_broker_handler::tests::broker_
unshare --user --map-root-user --net bash -ec 'ip link set lo up && python3 re/tools/broker_scene.py --check && python3 re/tools/broker_cli_probe.py --display-num 169'
```

## 101. 玩家构建与屏表

### 101.1 屏名、弹窗与广告时序

〔观测〕Linux `0x3af700` 和 `0x3af850` 都会经过 Godot 类型检查。全局表曾据字符串把它们归到 `na:gdext-glue`。前者实际按弹窗名查一次表，后者遍历实占桶设置各屏的可见性。对照 Android 的符号和 Windows 的 COFF 可定位两个方法。旧版同名 Rust 方法只供自测使用，运行时另有两条切换路径。

| 平台 | `show_pop_up` | `show_screen` | 字符串哈希 |
|---|---|---|---|
| Linux x86_64 | `0x3af700` | `0x3af850` | `0x47daa0` |
| Android arm64 | `0x3a5d60` | `0x3a5ea8` | `0x3ec230` |
| Windows x64（映像 VA） | `0x1801d0d20` | `0x1801d0e80` | `0x1800670e0` |

〔观测〕用三个发行库各自的哈希函数构造空表和两个带碰撞的 32 槽布局，每桶 40 字节。探针保留查表、遍历和分支，替代 Godot 类型检查、读写可见性、延后调用及释放 Variant。140 组输入在三端产生相同的有序调用记录，含大小写、非 ASCII、内含 NUL、查无此键、广告节点有无及进出对局。这个结果只比较给定桶布局，正常启动时哈希种子和顺序可以不同。

- 弹窗只在命中时写该节点为可见，其他节点没有写入。
- 切屏逐桶处理。未点名的 `background` 保留原状，点名时设置可见。普通屏按名字相等与否写可见性。
- 只对 `PlayScreen` 读旧可见性。有广告节点且状态改变时，先排入进入时的 `destroy_ad_view` 或离开时的 `create_ad_view`，再写可见性。

〔观测〕按钮命令与状态机共用 `GraphwarRootNode::show_screen` 和 `show_pop_up`，后者直接查 `HashMap`。场景子节点顺序只在开发配置中留作观测。相对 `9fe8d72`，新增两个无项目行号的 Linux 实现入口，全局表为 426 条 F1、76 条 `entry:no-loc` 和 2 条 `entry:split-loc`。331 条候选未动。Android 分组数不变。

### 101.2 玩家和开发配置

〔观测〕`player-build` 依赖 `gdext-bindings`。11 个类的自测方法已移到 `re/scaffold/`，内部互调直接使用 Rust 函数或字段。Linux 一键构建和 Windows 交叉编译的玩家 DLL 在 Godot 4.7.2 下都只增加原版 12 类、25 个公开方法、2 个属性、0 个信号，比较字段见[§96](#96-公开方法与平台回调)。开发配置复测仍多出 17 类，原版类上另有 489 个方法、9 个信号、16 个属性。`--exact` 同时拒绝多余类和多余成员。

〔观测〕Windows 试验使用临时 Wine 前缀。以 Godot 4.7.2 加载 Windows 原包内嵌的主包和同版原始 DLL 比较类表。玩家端 26 条场景回调与 §96 的 Linux 原版记录一致。另一次用原版 Windows DLL 执行这些回调，退出前已写出的 26 条记录也一致，但引擎随后报告信号 11。不能据此宣称原版启动退出测试通过。`--reference-scene` 可单独重试这条路径，默认检查只从 Windows 原版读类表。

〔观测〕修订前的复原 DLL 在同环境中也曾在打印 `GW2_CLIENT_READY` 后报告信号 11，进程返回 0。Wine 日志记录主线程卸载 DLL 后另一线程在原映像范围内发生访问异常。〔推断〕主线程的线程局部变量仍持有日志器，可能使监听工作延续到卸载阶段。没有定位到异常线程的具体职责。现在在扩展反初始化时主动释放这一引用，日志默认地址及访问条件仍见[§95](#95-调试日志和线程本地槽)。构建脚本同时检查退出码、错误及崩溃文本。

〔观测〕轻量与启用视频的玩家 DLL 均在全新 Wine 前缀中通过导入、主场景、类表、回调及两种退出检查。两种退出都先成功读取测试日志，一种先关闭 HTTP 连接，另一种保持连接直到引擎退出。〔未知〕原生 Windows 下是否存在相同的退出时序问题，及其他并发场景的表现。

### 101.3 复跑

第一项只执行本地机器码。场景测试在只有回环网卡的独立网络命名空间内运行，使用自己的 2.0.60 样本。Linux 玩家检查先按[构建说明](18-build.md)生成 `.gw2-build/client`。Windows 检查传入 Godot 4.7.2 标准版和本次编译的 DLL。使用 llvm-mingw 的视频构建另传 `--runtime`，目录中应有 `libc++.dll` 和 `libunwind.dll`。

```bash
.reference/venv/bin/python re/tools/screen_map_oracle.py --check
cargo test --offline --test root_foundation_truth popup_and_screen_calls_follow_original_bucket_order
python3 re/tools/classdb_scene.py --check
python3 re/tools/classdb_scene.py --check --exact --client .gw2-build/client
for probe in resource_scene logger_scene remote_output_scene broker_scene
do
  python3 tools/$probe.py --check --client .gw2-build/client
done
xvfb-run -a python3 re/tools/windows_classdb.py --check --engine "$GODOT_WIN" --dll "$PLAYER_DLL"
python3 re/tools/test_client_build.py
```

## 102. 根节点与玩家档案初始化

### 102.1 根节点入口

〔观测〕Linux `0x3a22f0` 从入口运行到 `0x3a2bab` 返回，`rdi` 指向新对象的输出区。`rsi` 指向的 24 字节基类句柄写进 `+0x1620`。Android `0x399dd0`、macOS x86_64 `0x12a300`、arm64 `0x16c244` 的符号均为 `<GraphwarRootNode as INode>::init`。原表把它列作邻居推断，曾有猜测认为该函数克隆已有对象。

[探针](../tools/root_init_oracle.py)在同一份映像里执行嵌套构造，模拟文件、环境变量、时钟、进程参数、线程本地存储、网络监听和 Godot 接口。五组参数和档案各用 `0xa5` 与 `0x5a` 两种填充值初始化输出区，只比较有写入证据的字段。参数缺省、显式地址、端口 0、错误地址与超范围端口都覆盖到。结果见[原版记录](../fixtures/root_init_truth.jsonl)。

| 调用点或顺序 | 运行结果 |
|---|---|
| `0x3a2311 → 0x416350 → 0x4166b0` | 新档案读一次 `user://player.config`，不写文件。根节点 `+0x16a8` 保留强引用。 |
| `0x3a239e → 0x3b5390`、`0x3a23b3 → 0x3aab20` | 解析参数。`+0x15e0/+0x1600` 分别保存目录与报告地址，`+0x16f8/+0x1700` 是申请的服务端口和广播端口。 |
| `0x3a27d0 → 0x44dd60`、`0x3a2868 → 0x3b6c70` | 根节点 `+0x16b0` 与线程本地槽持有同一日志器。模拟首选端口失败时可观察到第二次监听。 |
| `0x3a2891`、`0x3a28ed → 0x515b30` | 建立空屏表与后端订阅表。`+0x1668` 指向后端的 Rc 分配，后端载荷 `+0x1d0` 与根节点指向同一玩家档案。档案及日志器此时各有两个强引用。 |
| `0x3a2977 → 0x4ad380`、`0x3a2984 → 0x4c9190` | 构造 `+0x1670` 关卡表与 `+0x16a0` 贴图加载器。复核 21 个关卡条目及 119 个贴图持有位置。 |

〔逐位〕为各表提供同一初始哈希种子时，按屏表、后端订阅表、关卡表及 12 个贴图表的次序，第一项依次加一，第二项不变。返回时 `+0x1702..+0x1705` 为 `00 00 01 08`。`0x3a2b4d` 给 `+0x15d8` 写入 `1_000_000_000`，另见 `re/tools/media_capture_oracle.py` 中的提示到期对照。〔推断〕按秒和纳秒配对将到期字段表示为 `Option<Instant>`，原源码字段名未知。

复原端相应调整实际构造顺序。Rust 调用改用 `GraphwarBackend::new(Rc::clone(&player_config))`，需要独立默认档案的测试用 `GraphwarBackend::default()`。原 `FN_BUSY_CHECK` 更名为 `FN_CHECK_SAVE_LEVEL`。根节点保留解析后的报告地址，自动上报仍未启用。

### 102.2 玩家档案的初值和文件写回

〔观测〕对 Linux、Windows、Android、macOS 两个架构的 2.0.60 原始构造器，在第一次进入 `load` 时取样。两套外观均为 `yellow / regular_eyes / soldier_helmet`，名字为空、计数 0、静音关闭。Linux、Windows 和两个 macOS 构建的 `+0xac` 为 1，Android 在 `0x391678` 一并清零 `+0xac/+0xad`。复原端按目标平台设置该初值。〔未知〕缺少 iOS 样本，暂用桌面初值。

〔逐位〕Android 运行 `new → load` 实际读盘分支，Godot 的文件与环境调用由内存桩替代。沿用 Linux 语料中以构造开始的 28 组，名字、当前外观、计数、静音与环境查询序列相同。有 10 组的保存用外观不同。Android `0x391cd8` 检查 `+0xac`，为 0 时保留初值。这里仅覆盖读档，不能推断后续平台回调或交易状态。

〔观测〕从相同的已知状态开始，五个构建各执行 49 次变更，捕获 19 次 `save` 调用。Windows 另有具名 `set_name` 及 `set_muted`，加入后是 69 次变更、39 次保存调用。每次调用保存时的字段和方法返回后的状态均与 Linux 夹具一致。这项检查在保存入口截取，Linux 完整保存字节另由 `player_config_oracle.py` 检查。

〔观测〕Godot 4.7.2 两个 Linux 场景在各自临时数据目录中各跑六组。缺文件、环境变量回退、空用户名、中文、重复键、回车换行和无效布尔值均有样本。逐项比较启动、打开玩家页、静音、改名、再次切换静音和释放场景时可见的名字或文件内容。现有文件在启动和打开玩家页时原样保留，缺失时不自动建立。首次静音操作才写出五行，名字变化时立即写回。

相对 `c6c81f4`，Linux 增列 10 个无项目行号入口，包括根节点构造、后端构造和档案八个方法。原先 6 项为未知、2 项为候选、1 项据库内行号归入标准库、1 项据字面量归入引擎绑定。当前 514 个实现入口含 426 条 F1、86 条无项目行号和 2 条拆段，329 条候选含区域 159、邻居传播 169、字符串 1。未增加 Android 源码组。

### 102.3 复跑

最后四项在仅有回环的独立网络中运行。

```bash
for tool in player_config_oracle profile_platforms root_init_oracle root_args_oracle logger_oracle resource_oracle level_manager_oracle media_capture_oracle
do
  .reference/venv/bin/python tools/$tool.py --check
done
cargo test --offline --test player_config_truth --test root_args_truth
python3 re/tools/profile_scene.py --check
python3 re/tools/resource_scene.py --check
python3 re/tools/classdb_scene.py --check
python3 re/tools/logger_scene.py --check
```

## 103. 战役胜利后的存档时机

### 103.1 从根节点读到结算胜方

〔观测〕Linux 2.0.60 战役路径有两处直接调用 `GraphwarRootNode::check_save_level`（`0x3afcf0`）。自动返回 `Setup` 时 `0x3a7cd3` 先调用，`0x3a7cd8` 再检查旧状态决定是否停服并回到选关页。`0x3a8a09` 才写根节点的新状态。主动点 `exit_play` 时 `0x3b385f` 先调用，再切屏、清掉选关并停客户端。单独进入 `EndingGame` 只更新胜负弹窗，不提前存档。

| 原版读点 | 继续执行所需条件 |
|---|---|
| `0x3afd0a` | 根节点 `+0xb0` 首字不等于 `1 << 63`。空串仍能通过。 |
| `0x3afd1a` | 根节点 `+0x1705` 上一帧观察到 `EndingGame`（6）。 |
| `0x3afd43` | 根节点 `+0x1668` 所指后端的载荷 `+0x1e0` 有客户端。 |
| `0x3afd51..0x3afdb0` | 从客户端容器调 `0x46be70` 取得 `GraphwarGameStateManager`。`RcInner +0x137` 即值内 `+0x11f` 的胜方字节必须为 0（第一队胜）。 |
| `0x3afdb5..0x3afdde` | 根节点 `+0x16d0` 有战役控制器。此时后端和管理器已解除借用，独占借用控制器，传 `self+0xb0` 给 `0x4183b0`。 |

〔观测〕胜负弹窗自身也在 `0x3da29e` 调 `0x46be70` 并在 `0x3da2e9` 读同一字节。两处都用结算留下的值。旧实时端到显示弹窗时就保存，并根据当下存活队伍重新判胜。这会过早写入，且有机会在清场后拿错胜方。现已共用原版的模块读取路径。Rust 测试接口去掉早期模拟用的 `SaveLevelInputs`、`SaveLevelDecision` 与 `SaveLevelSkip`，当时两个 `on_check_save_level` 回调接收尚未清空的 `&RootControlState`。§348 后该类型仅用于研究端。

〔观测〕`0x3b0dc7..0x3b0dd5` 写三个字，后两字在 `0x3b2bac..0x3b2bb3` 作为指针、长度取出。销毁时 `0x3b2dfa..0x3b2e17` 用第二字和首字释放内存。`0x3b2db2/0x3b2e1d/0x3b401a/0x3b418d` 只写空值哨兵。〔推断〕关卡键的源码类型是占 24 字节的 `Option<String>`。

### 103.2 原版机器码与实际场景

〔逐位〕`re/tools/check_save_level_oracle.py` 执行 Linux 后端构造、客户端注册、存档条件和嵌套存档方法。65 条记录覆盖 9 个旧状态字节与 4 个胜方字节的组合、空槽、异常键、已有进度与写入失败。比较开关文件、模式、写入文本与按钮可见性。文件和节点在引擎边界替代。另在五份独立实例中捕获原版 panic 位置，分别是根节点 `656:54` 后端借用、客户端 `152:22` 容器借用和 `152:49` 缺模块、根节点 `661:47` 状态借用和 `676:42` 战役控制器借用。`re/tools/campaign_control_oracle.py` 独立复验控制器 91 例。

〔观测〕`re/tools/campaign_scene.py` 在同一 Godot 版本中启动 Linux 原版与复原端，隔离用户目录，按实际生成的位置计算直线并提交。每局对照八个时点的屏幕显隐、胜负文案、下一关按钮和文件字节。首关无存档时分别点退出、等待自动返回，两边都在返回选关页时首次读到 `level_0`（7 字节）。已有 `level_3` 重玩首关保留进度。已有 `level_6` 时故意打偏第八关，第二队胜且未解锁第九关。原版曾报多边形三角剖分失败，脚本单列此条引擎诊断。各局独立生成，不比较随机地图、像素或墙钟耗时。

〔观测〕Linux `0x417ef0/0x418170/0x4183b0` 分别是解析、读取和保存方法。先前因字符串或标准库行号被归入引擎和标准库。补记这三个表外入口后，Linux 全局表有 517 个实现入口（426 + 89 + 2），待查线索仍为 329 条。F1 与 Android 源码组数均未变。

在只有回环网卡的网络命名空间中运行场景检查。玩家构建可追加 `--client .gw2-build/client`。

```bash
.reference/venv/bin/python re/tools/check_save_level_oracle.py --check
.reference/venv/bin/python re/tools/campaign_control_oracle.py --check
cargo test --offline --test campaign_control_truth --test root_foundation_truth
python3 re/tools/campaign_scene.py --check
```

## 104. 按钮的字段和回调顺序

### 104.1 五份映像中的按下与松开

〔逐位〕`re/tools/button_platforms.py` 执行 Linux、Android、Windows、macOS Intel 与 ARM 的 `GraphwarButton` 构造、按下、松开、点击、逐帧处理。时钟、字符串 API、订阅者和临时串释放在调用边界替代，长按动画槽置空。用两种底色初始化内存，只比较有效字段。每份映像按各自空值编码读取后，20 步的时刻、时钟调用数、35 次回调的顺序、文本和回调内观察到的时刻状态一致。另跑 2.0.53、2.0.54、2.0.57 的六个 Mac 切片，所比字段相同。

| 相对偏移 | 原版观测 |
|---|---|
| `+0x00`、`+0x18` | 两个独立空槽。Linux `0x4e411d` 从父节点查找 `AnimationRect`，结果写第一槽。按压和释放只检查第二槽。 |
| `+0x38/40/48` | 订阅表容量、指针、长度。空表为 `0/8/0`。每项两个机器字。 |
| `+0x50/58` | 初值 0 秒、500000000 纳秒。按压派发路径没有用它判断时间。 |
| `+0x60/68` | 按下时的读钟结果。未按下时 Linux、Android、Windows 的后一个字为 `10⁹`，Mac 两架构为 `0xffffffff`。空值下不比较前一个字。 |
| `+0x70` | 24 字节基类句柄。 |
| `+0x88/90` | 普通文本和长按文本。两个构造返回值各自进入对应字段。 |

〔观测〕Linux `0x4e42bb..0x4e42df` 先测长按文本。空文本保留按下状态。有文本且已按下时先复位，再读订阅表长度。即使没有订阅者也只消耗一次。`0x4e434f/0x4e4370` 为每一项单独格式化和调用。点击走 `0x4ef5ef/0x4ef610`，读取另一个属性，保留按下状态。单独注入动画对象时，按下在 `0x4ef39d` 读钟，借到动画对象后才在 `0x4ef3e2` 再读一次。Linux 的两个句柄、信号和动画分支见 `re/tools/graphwar_button_oracle.py`，动画的绘制参数见[客户端说明](16-client.md) §19.7。

〔观测〕Windows COFF 保留 `GraphwarButton::add_pressed_callback` 真名。RVA `0x30a60` 从空表连续追加五个不同的回调，容量依次为 4、4、4、4、8，重分配后仍按追加顺序派发。`0x30ad0/0x30b20` 和 `0x30b70/0x30bc0` 两对生成方法读取对应字段，写入时先释放旧串。此处替代了引擎的复制与释放函数。

〔推断〕时长与按压时刻分别使用 `Duration`、`Option<Instant>`。源码字段名称和类型没有调试信息直接确认。发布配置在本机 Linux 与交叉编译 Windows x64 上静态检查按钮的全部偏移和 152 字节大小，动画节点为 40 字节。调试计数、手工推进时间和脚本回调仅在开发构建中保留。〔未知〕原版何处会填入第二个动画句柄，Mac 本机重编译后的具体空值布局。

### 104.2 谁向按钮表订阅

〔观测〕Linux `0x3a37be`、`0x3f0353` 已经持有管理器的独占借用，首参数指向相应管理器载荷。`0x3aaca0/0x3f00b0` 只检查后代，找到按钮后继续递归，整棵子树使用同一首址。普通管理器从根节点开始，函数管理器从 PlayScreen 开始。`re/tools/function_button_oracle.py` 核实借用标记、两个管理器的身份和先后追加的订阅项。代码将 `push_subscriber` 改回 `add_pressed_callback`。两个 `find_buttons` 直接更新各自管理器的首字段，原先用于模拟树的 `button_manager::Node` 和自由函数已退出运行库。

〔观测〕`re/tools/function_button_live.py` 在同一 Godot 中运行原版与复原端。原版 `FireButton` 属性为空串和 `fire`，有三个自连信号。其父节点下有一个 `AnimationRect`，初始化后的主场景中没有 `GraphwarLongPressAnimation` 实例。测试暂停根节点，单独让按钮处理帧，把两个属性临时改成能插入函数框的字符。在 15 步里各取即时、下一帧、再下一帧三个样本。按下后同帧松开无长按输入，保持按下到下一帧输入一次。按下时属性为空、后来补上文本也能派发。点击和长按同帧时先出现普通字符。这里直接触发按钮信号，未测物理触屏到信号的耗时。开发与玩家构建另对照 1238 组按键、774 组物理键事件、32 组焦点路由和提交。

### 104.3 入口审计

〔观测〕Linux 的六个按钮入口和两个管理器递归入口补入全局表，之前五条归入引擎、两条归入标准库、一条未知。`0x92bc91`、`0x92c8cf` 的 `cmp eax, 0x4e414e` 比较 ASCII `NAN`，相等时分别加载单、双精度 NaN。数值恰好落在 `ready` 内 `0x4e414a` 的 `lea` 末字节。入口校验现在复解命中指令，排除这种比较操作数。另用同值跳转、重定位与 GOT 正对照检查误判。Linux 全局表现有 525 个实现入口（426 + 97 + 2），剩余线索 329 条。Windows 的追加回调方法没有增加 Linux 入口计数。

在只有回环接口的网络命名空间中运行场景检查。历史版本需本地参考包。

```bash
P=.reference/venv/bin/python
$P re/tools/button_platforms.py --check --history
$P re/tools/graphwar_button_oracle.py --check
$P re/tools/long_press_oracle.py --check
$P re/tools/function_button_oracle.py --check
$P re/tools/test_global_triage.py
python3 re/tools/function_button_live.py
python3 re/tools/function_button_live.py --client .gw2-build/client
for name in input setup; do
    python3 re/tools/${name}_room_live.py --check
    python3 re/tools/${name}_room_live.py --check --client .gw2-build/client
done
```

### 104.4 长按动画的层级和重绘

〔观测〕2.0.60 的 Android 独立方法符号中只看到了 `draw`。Windows COFF 还给出了 `GraphwarLongPressAnimation` 的 `IControl::ready` 和 `process`。Linux 把这两段代码编进了虚派发包装。下表 Linux 地址取自 `fixtures/classdb_bindings.tsv` 和对应指令，Windows 列为 RVA。

| 回调 | Linux 包装与处理入口 | Windows 方法 | 观测到的引擎调用 |
|---|---|---|---|
| `ready` | `0x4d8040 → 0x42da30` | `0x44a40` | `set_z_index(10)` 一次 |
| `process` | `0x4d7ec0 → 0x430bf0` | `0x44ab0` | `+0x20` 不等于 `10⁹` 时 `queue_redraw()` 一次，等于时跳过 |

〔逐位〕`.reference/venv/bin/python re/tools/long_press_callbacks.py --check --windows` 替代绑定借用、类型检查和引擎调用，执行两端原版指令。分别给启动时刻写入两种空值载荷、纳秒 0 和 999999999。每例执行一次 `ready`、两次 `process`，40 字节实例内容与执行前一致。两端都先设置层级，空闲时没有重绘请求，活动时两次都请求重绘。停止时机见[绘制实参](16-client.md#197-graphwarlongpressanimationdraw0x4d8100)。

〔观测〕§104.3 的 `function_button_live.py` 另建一个实例，入树前把 Z 设为 −4，入树后读到 10 且启用了处理帧。手动改为 19 后过两帧仍为 19。修复前复原端读到 −4、未处理帧，修复后与 Linux 原版相同。该实例与 §104.2 的主场景计数分开。〔未知〕原版何时填入按钮的第二个动画句柄，仍未由这些回调证明。

## 105. 输入框跨局状态和回调

### 105.1 第一回合退出再进入

〔观测〕在 Godot 4.7.2 中装入 Linux 2.0.60 的库和资源包，`re/tools/campaign_scene.py` 经主菜单进入第一关（`level_0`）。第一局在屏幕键盘上点 `1`、`8`，点退出并确认，再进同一关。以下状态在原版和复原端都出现过。场景保持同一实例。

| 取样处 | 框内原文 | 可编辑 | 正在编辑 | 有焦点 |
|---|---|---|---|---|
| 第一次进入对局 | 空 | 是 | 是 | 是 |
| 第二次开局，尚未显示对局页 | `18` | 否 | 否 | 否 |
| 第二次进入对局 | `18` | 否 | 否 | 否 |
| 屏幕键盘移到末尾，再按 `+`、`1` | `18+1` | 否 | 否 | 否 |
| 补上避开靶子的斜率，用屏幕发射键提交，进入下一回合 | 保留提交的函数 | 是 | 是 | 是 |

〔观测〕另两轮从首回合命中靶子开始，分别在结算窗点退出和等自动返回。重开第一关后均保留了旧函数和上次的偏移标签，输入框仍是只读。每局的斜率按本局靶子位置计算，只检查同一实例跨局是否保留内容。更换场景实例、移动端触屏键盘和任意网络延迟下的表现未测。

〔观测〕Linux `0x4fd7cb..0x4fd7f1` 只在等待函数时比较本局计数和输入框 `+0x38/+0x3c`，`0x4fdc06/16` 在本地新回合写入。清空 `+0x30` 的当前候选不会同时清空这个计数。`0x3b2bba → 0x5147b0` 等待玩家后在 `0x5147ea` 尾调服务器的关卡请求，随后 `0x3b2bc4` 跳至 `0x3b425c` 返回。复原端移除了命令内额外的 250 ms 收包等待上限和强制换屏，也取消了关服时清空输入框、标签与计数。开局命令返回后由普通帧驱动客户端，准备阶段可以先令输入框只读。测试脚本等到真正收到关卡状态才检查实体。

### 105.2 字段和查找时机

〔观测〕Linux 2.0.60 输入框的读写位置如下。类型是依据访问指令、Windows 具名方法与本仓绑定布局作的〔推断〕。玩家构建在 64 位 release 校验偏移和 128 字节总长。开发构建另有计数、观察信号与 Callable 订阅。

| 偏移 | 所见访问 |
|---|---|
| `+0/+0x18` | `0x4f23c1/23cb` 与 `0x4f2468/2472` 分别写 24 字节的标签和按钮查找结果。 |
| `+0x30/+0x38` | 当前士兵和上次接管输入时的回合号，每项含存在标记和 32 位编号。 |
| `+0x40` | LineEdit 基类，`0x4f2221` 取 `+0x48` 读文本。 |
| `+0x58/+0x68` | 编辑和提交各占两个机器字。`0x4f231c` 送原文。`0x4f4275` 送四字节 `fire`，随后 `0x4f42a3` 请求焦点。 |
| `+0x78` | 最后写图标用的模式。`0x4fe248` 把 2 当为空，`0x4fe429` 写回当前模式。 |

〔观测〕`force_update_cb` 在 `0x4f231f` 只用标签决定是否同时查找 `OffsetLabel` 和 `FxTextureButton`。首次取得标签时 `0x4f2481` 先调一次字号计算，末尾 `0x4f2ad0` 再调。`0x4f250a` 和逐帧处理的 `0x4fd5a3` 都按名查根节点。更新回调返回后重新取编辑框文本。`0x4fe1ea` 检查按钮，有按钮且模式变化才取根节点 `+0x16a0` 的贴图加载器。

〔观测〕在窗口根部先放入同名控件，`re/tools/input_room_live.py` 比较三种摆放各七个取样点。输入框选择先出现的外部控件，缓存后改名仍向旧句柄写入。同模式下手工清掉图标后不会立即重设，切至微分模式再切回时依次写 `dx_dy_option` 和 `fx_option`。先缺标签可以在下次刷新补到。若先有标签、缺按钮，随后补按钮也不会重查。图标比较资源文件主名，导入后扩展名与像素不在此项比较中。

〔观测〕Linux `0x4f1c14` 起按 UTF-8 字节数估宽，缩小后的字号即使截断为 0 也经 `0x4f1c57` 汇入 `0x4f1c97` 写覆盖值。场景探针先把覆盖值设为 91，再分别填入 4096 个 ASCII 字母和 8192 个 π。两次原版的覆盖属性都为 0，有效字号则读到主题值。清空输入后恢复为视口宽度除以 30 取整。无窗口运行时两端视口宽度不同，分别按自身宽度检查。

### 105.3 Windows 回调和 Linux 起点

〔观测〕Windows 2.0.60 COFF 的 `set_update_callback`（RVA `0x38220`）与 `set_button_callback`（`0x38190`）各自替换一个槽。`re/tools/input_callbacks.py` 交替安装四个带不同虚表的模拟捕获，执行五轮 `force_update_cb` 的回调前段和 `on_text_submitted` 全路径，最后进 `0x47f60` 的析构。原回调先析构再被覆盖，大小为零时跳过释放，析构函数指针为空时仍释放非零大小的分配。引擎取值与字符串格式化由探针提供。Linux 的真实回调安装和按键覆盖另见 §67、§69、§104。

〔观测〕六个无项目行号的方法由按钮探针执行，`gui_input` 另有 471 组事件。后者的 FDE 为 `[0x4fedc0,0x4ff3d1)`，内部两个 Ghidra 起点只计切段。新增七个入口中，旧分类有六个引擎胶水、一个标准库。全局表至此有 532 个实现入口（426 + 104 + 2），待查线索仍为 329 条。

场景命令在仅有回环接口的网络命名空间运行。默认使用已部署的开发版，加 `--client .gw2-build/client` 检查玩家版。

```bash
P=.reference/venv/bin/python
$P re/tools/input_callbacks.py --check
$P re/tools/function_input_oracle.py --check
$P re/tools/function_button_oracle.py --check
$P re/tools/input_room_oracle.py --check
$P re/tools/test_global_triage.py
python3 re/tools/function_button_live.py
python3 re/tools/input_room_live.py --check
python3 re/tools/campaign_scene.py --check
```

## 106. 回放控制和录制器替换

### 106.1 后端的两个可选槽

〔观测〕Windows 2.0.60 保留了两层同名来源。下表是 COFF 的 RVA。前七行先检查后端内联客户端的首字，再检查播放器的判别值。Windows 在 `+0x1e8` 取客户端，Linux 在 `+0x1e0` 取。无客户端或无播放器时跳过操作，查询暂停返回 false。只查剪辑点时不要求有客户端。

| GraphwarBackend | RVA | GraphwarReplayPlayer | RVA |
|---|---|---|---|
| `pause_replay` | `0x12e510` | `pause` | `0x18efe0` |
| `toggle_replay_pause` | `0x12eba0` | `toggle_pause` | `0x18dd70` |
| `is_paused` | `0x130580` | `is_paused` | `0x18f3a0` |
| `go_to_first_replay_checkpoint` | `0x12fbc0` | `go_to_first_checkpoint` | `0x18e730` |
| `go_to_next_replay_checkpoint` | `0x12f720` | `go_to_next_checkpoint` | `0x18e5a0` |
| `go_to_previous_replay_checkpoint` | `0x12fd70` | `go_to_previous_checkpoint` | `0x18e920` |
| `advance_replay_tick` | `0x12ea60` | `go_to_next_tick` 的指令内联到后端，两处都尾调 `inject_events` | `0x18e580`、`0x18de90` |
| `get_next_clip_checkpoint` | `0x12f190` | `get_next_clip_checkpoint` 的查找循环也出现在后端 | `0x18e8a0` |

〔观测〕`re/tools/replay_backend.py` 按 2 种客户端状态、3 种播放器状态和 2 组参数实跑前七个入口，共 84 次。探针在播放器被调方法或 `inject_events` 入口读取参数。另直接调四次播放器单步，两条路径都在游标缺席时从 0 开始，有游标则按 usize 加一，目标 tick 按 u32 加一。最大值回绕是人工边界。两层共 350 次剪辑查询走完整查找，覆盖空表、重复和最大值，均取严格大于当前值的首项。〔未知〕两处内联的原始 Rust 写法。现场对照不确定泛型或参数的源码拼写，复原端在注入事件时另借宿主观察步数与画面事件。

### 106.2 事件交付和录制

〔观测〕Windows `GraphwarGameClient::inject_event` 在 `0x130fc0` 搬入 72 字节事件，用客户端队列地址和临时模块弱引用在 `0x131011` 调 `handle_server_remote_event`。三次受控调用中，弱计数在调用期间从 11 变为 12，返回后恢复。`process_events` 和 `subscribe_to_event` 只需把接收者移到内联处理器 `+8`，从 `0x1314c0` 和 `0x131f70` 分别转入 `0x134690`、`0x134960`。这些探针截在被调处。交付与处理队列的不同时间点由 §31 的 Linux 执行轨迹交叉检查，14 场共 153 步。冻结目录另有 401 份文件、103,183 条事件、2,754 个普通检查点、1,591 个剪辑点和 5,568 组 Linux / Android 查询。

〔观测〕Windows `start_game_recorder` 从 `0x132150` 到 `0x13218e`，构造和安装都在同一次模块容器独占借用中。Linux 本地联机路径在 `0x51564c` 调 `0x3d5260`，在 `0x515658` 调 `0x469c70`。让原版同一个客户端第二次执行 `0x515611..0x515660`，总订阅数由 101 增到 133，模块表仍有 23 项。旧对象的强计数归零，32 个闭包仍持有弱引用。新对象的原始计数是 1 强、34 弱，后者包括一个隐式弱引用和自引用。复原端撤去重复安装前的断言。〔未知〕原版正常界面操作能否在同一个客户端上重复进入。

### 106.3 实际场景与统计

〔观测〕`re/tools/replay_scene.py` 在独立用户目录中一次只放一个文件。通过列表行进入回放，按两次下一处、一次上一处、两次播放或暂停、一次上一处和一次下一处。采集初始值、按下后立即读值、四帧后读值。`1782640359`、`1782640520`、`1782640836` 各 15 组，比较可见性、计时文字、公式、可编辑状态、按钮图标资源主名和画布直接子节点数。第二份的时间文字从 5 到 4 再返回 5，第三份跳回时公式恢复为 `-11.54`。这里没有比较像素或精确时钟相位。初次无窗口试验的原版小视口在加载回放时发生布局消息队列耗尽，正式比较两端都指定并检查 1920×1080。

〔观测〕§30 的录制器构造、读取器两入口和会话切换中的 `stop_client`（Linux `0x5147f0`）各有一个已执行的 Linux FDE。原分类分别涉及两条游戏逻辑推断和两条引擎胶水推断。全局台账至此 536 个实现入口（426 + 108 + 2），其余待查线索 327 条。Windows 的独立方法与 Linux 函数内部指令不另加到 Linux 分母。

`live_replay_check.py` 和 `replay_scene.py` 在仅有回环的独立网络命名空间中执行。前者使用开发版，后者也可加 `--client .gw2-build/client` 核对玩家版。

```bash
P=.reference/venv/bin/python
$P re/tools/replay_backend.py --check
$P re/tools/backend_subscription_oracle.py --check
$P re/tools/game_recorder_oracle.py --check
$P re/tools/replay_reader_oracle.py --check
$P re/tools/replay_player_oracle.py --check
$P re/tools/replay_control_oracle.py --check
$P re/tools/replay_capture_oracle.py --check
python3 re/tools/live_replay_check.py
python3 re/tools/replay_scene.py --check
```

## 107. 准备页请求与事件缓冲

### 107.1 哪一层接收按钮

〔观测〕§66 的 Linux 内联位置由 Windows 2.0.60 COFF 补足方法名。表中的编号是事件判别值。后端先检查内联客户端，再进入入队逻辑。两层都保留独立方法名，但在下表这些 Windows 后端函数中，写入队列的客户端逻辑已经内联。

| 编号 | 后端方法与 RVA | 客户端方法与 RVA |
|---|---|---|
| 11 | `request_team_change` `0x12eb30` | `request_change_team` `0x131fe0` |
| 12 | `request_remove_player` `0x12ed00` | `request_remove_player` `0x1322b0` |
| 16 | `request_add_soldier` `0x12eaa0` | `request_add_soldier` `0x131f80` |
| 17 | `request_remove_soldier` `0x12eef0` | `request_remove_soldier` `0x132310` |
| 18 | `request_axis_mode_change` `0x12f210` | `request_axis_mode_change` `0x132370` |
| 19 | `request_function_mode_change` `0x12f740` | `request_function_mode_change` `0x132570` |
| 20 | `request_turn_mode_change` `0x12f2f0` | `request_turn_mode_change` `0x132510` |
| 21 | `request_time_mode_change` `0x12f280` | `request_time_mode_change` `0x1324b0` |
| 31 | `button_pressed` `0x12e730` 的 `start_game` 分支 | `request_start_game` `0x131f10` |

〔观测〕`re/tools/backend_requests.py` 在本地 DLL 上运行上述入口。前四个请求各取 0、`0x12345678`、`0xffffffff`，余下各取一次。未装客户端时 17 次调用均跳过。装入客户端后，两层入口分别以直接与缓冲方式写入，合计 68 个请求，按序读回编号和玩家号。主队列的起始下标为 60、容量为 64，覆盖跨过末端的情况。Windows 原版 `add_event` `0x18c9c0`、`get_event` `0x18cac0`、`send_buffer` `0x18c860` 和 `clear_buffer` `0x18c980` 均直接执行。缓冲区在提交前不影响出队，连续提交不重复，清空缓冲区不改变开关。

〔观测〕`request_add_bot` `0x12e860` 和 `request_lock_change` `0x12eb10` 由后端转给 `0x1314d0` 和 `0x132040`。16 次检查停在客户端入口，锁操作没有玩家号。连接状态另从 `GraphwarGameClient::get_connection_state` `0x1321d0` 实跑到 `0x180aa0`，替代按类型取模块的调用。四个状态均在无竞争的锁下读取，返回后借用、强引用计数和锁字节复原。Linux 请求载荷另见 §66、§68。

### 107.2 两个字符串的所有权

〔观测〕Windows `set_game_name` 在 `0x12e6b0` 接管房间名（后端 `+0xf8`），有客户端时把已存的字节切片交给 `0x1323d0`。`function_text_update` 在 `0x12ebc0` 给输入原文另存副本（`+0xe0`），有客户端时把原输入交给 `0x131620`。`fire` 分支在 `0x12e7c7` 再复制缓存，随后才判断客户端是否存在。Linux 对应复制点为 `0x514aa6`。六组输入含空串、多字节字符、内嵌零和无客户端的情况，检查数据指针、长度、房间名容量以及释放。后端的 bool 返回值供测试记录转发，原始返回类型和可见性未知。

〔观测〕本次将 Linux `send_buffer` `0x3d3410` 和 `add_event` `0x3d3530` 从邻居传播线索改列为直接执行的入口。全局表至此 538 个实现入口（426 + 110 + 2），待查线索 325 条。原版每个队列条目占 72 字节。此批次的复原端已有同尺寸的 `GraphwarEvent`，但队列中仍放 56 字节的 `QueuedEvent`，通过转换接入网络与录像。指认这两个入口不能证明元素布局已经对齐。后续对照见 §108。

场景命令使用独立回环网络，开发版与玩家版分别运行，后者加 `--client .gw2-build/client`。

```bash
P=.reference/venv/bin/python
$P re/tools/backend_requests.py --check
for t in setup_request setup_control setup_rows setup_chat setup_messages input_delivery game_client function_manager function_request; do
    $P "tools/${t}_oracle.py" --check
done
python3 re/tools/input_room_live.py --check
python3 re/tools/setup_room_live.py --check
```

## 108. 共享事件队列与原样转发

### 108.1 两个容器使用相同的元素

〔观测〕Linux 2.0.60 的 `GraphwarEventQueue` 占 64 字节。`0x3d3530` 按 `+0x38` 的开关把一条事件移入 `+0x00` 的主队列或 `+0x20` 的暂存区，两边步长均为 72 字节。`0x3d3410` 依次克隆暂存事件到主队尾，清空暂存长度，保留分配和开关。见 §29 的事件布局和 §107 的入口归属。

〔逐位〕`re/tools/event_queue_oracle.py` 用原版 `0x5041b0` 解码 §29 的 74 份样本，检查首字，再用原版 `0x504500` 读取实际队列槽。主队列预留 96 格，从下标 58 开始，写入跨越环形末端。直接入队 74 次和暂存 74 次均能还原输入字节。另一次从已有 72、73 两条事件的主队列开始，提交暂存区后依次读出这两条和 0 至 73，再提交一次仍是原顺序的 76 条。两次读回的全部重编码均与输入逐字节相同。〔观测〕第 4 号事件的两个非空版本串在提交后各有新地址。

### 108.2 转发器借用了哪一个事件

〔观测〕同一探针保留 Linux 客户端的订阅表，连接线程按脚本执行，套接字读写经内存替身。主队列和暂存区各跑一轮。每轮投递 26 条，`process_events` 在 `0x3d3841` 的出队副本位于 `rsp+0x50`。24 次 `forward_event`（`0x459690`）的第二实参均指向当前这份副本。两条对照为 `BanConnectionRequest`、`ClearBansRequest`，都出队，均未进入该转发器。

〔逐位〕每轮写出 24 帧共 1,302 字节，包含大端长度前缀。第 4 号 `NewConnectionRequest` 特意传入非默认版本文本。两个字符串完全保留。正常握手的 `2.0` 和 `60` 由连接处理器入队前构造，不能等到写流才补齐。

〔观测〕复原端移除了 56 字节的 `QueuedEvent`、纯判别值条目和两种远端入队包装。主队列、暂存区、管理器、录制和网络发送共用 `GraphwarEvent`，录制器在取得时钟后克隆事件。编号列表仅供离线检查。原版样本的字节对照不涵盖未初始化填充、绝对指针、真实网络调度或全部原始源码签名。上行与下行处理器的输入仍有各自的适配类型。

```bash
P=.reference/venv/bin/python
for t in event_layout event_queue client_connection server_connection game_recorder manager_sync game_client room_cycle function_manager backend_subscription replay_player server_loop; do
    $P "tools/${t}_oracle.py" --check
done
cargo test --offline --test event_layout_truth
cargo test --offline --lib shared_queue_forwards_original_bodies
```

## 109. 订阅键与回调投递

〔观测〕`re/tools/event_handler_oracle.py` 在 Unicorn 中执行原版订阅、扩表、解码、入队、冲刷暂存与投递。回调由探针提供，拦截随机种子来源和 panic 终点。Windows 还执行具名构造器，其他平台从已有队列和空订阅表起步。下表为 2.0.60。另行复跑的 2.0.53、2.0.54、2.0.57 各两份 macOS 切片只作历史对照。

| 平台 | `subscribe_to_event` | `process_events` |
|---|---|---|
| Linux x86_64 | `0x3d38f0` | `0x3d3630` |
| Windows x86_64，DLL RVA | `0x134960` | `0x134690` |
| Android arm64 | `0x486bc8` | `0x486970` |
| macOS x86_64 | `0x33040` | `0x32d60` |
| macOS arm64 | `0xede7c` | `0xedc30` |

〔观测〕Windows `new` 在 RVA `0x136090` 接管队列的 Rc，强计数不增加。56 字节对象首字是队列指针，余下是外表。Linux `0x3d38f0` 先按名字长度和字节分派，72 个名字中有 3 个要拼合指令里的重叠片段。`0x3e6830` 接到 18 个待析构样本，其中 17 个首字为高位加编号，`GameInfo` 首字为零，符合空房名容量。第 62、64 号都解析 `127.0.0.1:8080`。这些临时值没有进队列。

〔逐位〕在每份样本中按编号顺序登记 72 个名字，再登记两次 `tick_event`。逐桶核对外键、内层 u32 编号、回调数据指针及虚表指针与实参的关系。外层 72 桶，内层合计 74 项。三条 Tick 分别取得 1、73、74。逐项比较的是有效占用项，桶位置与运行时地址不跨进程比较。

〔观测〕9 个无效名字含大小写变化、尾零、超长、`game_heartbeat_event` 和 `version_info_event`。都在 `graphwar_event_handler.rs:454:17` 触发 `explicit panic`，计数器与空表不变。Linux 在 `0x3d469a` 准备参数、`0x3d46ad` 调用。合法分支到 `0x3d4e15` 才取号。队列有共享或独占借用时，投递都在 `467:42` 触发借用冲突。

〔观测〕直接与暂存两轮各送入 §29 的 74 种事件，逐次核对回调编号、事件首字和队列借用。冲刷前暂存区没有投递。每轮 Tick 调用三次，63 和 65 均出队且无回调，其余每种一次。两种队列都排空，暂存开关保持原值。Linux 另在 `TickRequest` 的探针回调中进入原版 `add_event`，同轮先投递已排队的 `TickReply`，再投递新追加的 Tick。多个回调随内表占用桶顺序变化。

〔逐位〕Windows 另调用 `clear_buffer`（RVA `0x18c980`），核对清除后仍保留暂存分配和开关。再直接入队并以 `get_event`（`0x18cac0`）逐项弹出，74 份重新序列化的字节与输入一致。只有暂存和彻底排空时，主队列返回相同的 `0x800000000000004a`。

〔推断〕Rust 以 `Discriminant<GraphwarEvent>` 表达 8 字节外键，回调接收事件借用。普通订阅直接交付 `Box<dyn FnMut(&GraphwarEvent)>`。主路径处理到队列空为止，收集编号的观察接口在 `_scaffold`。原始类型别名、已优化掉的样本字段、原子内存序的源码写法与哈希随机种子均未知。§22 给出 Android 的原子指令。

```bash
P=.reference/venv/bin/python
$P re/tools/event_tags.py
$P re/tools/event_tags_arm64.py --verify
$P re/tools/event_handler_oracle.py --check --history
$P re/tools/id_maker_oracle.py --check
$P re/tools/manager_constructor_oracle.py --check
$P re/tools/manager_callbacks.py --check
cargo test --offline --test events
cargo test --offline --lib graphwar_event_handler
```

## 110. 远端事件与房主判定

### 110.1 上下行入口

〔观测〕`re/tools/remote_platforms.py` 复查 Linux 的调用点与 FDE 范围，以 `0x9bac98 → 0x3c2530` 和 `0x3c30c1` 验证重定位槽扫描。`0x45b480`、`0x45b4fd` 传连接号、完整事件、当前流、队列和模块弱引用给上行入口。下行入口在回放处被调用三次（`0x3d634d`、`0x3d74be`、`0x3d7568`），另有连接处理器的 `0x459735`、`0x45a13f`、`0x45a19c`。按静态调用点计数。六处都交付事件、队列和模块弱引用。Windows `GraphwarGameClient::inject_event` 的临时弱引用见[§106](#106-回放控制和录制器替换)。

| 2.0.60 | 上行 `handle_client_remote_event` | 下行 `handle_server_remote_event` | `is_leader` | `get_module_wk` 玩家管理器 |
|---|---|---|---|---|
| Linux x86_64 | `0x3dee00` | `0x3e2830` | `0x3e5910` | `0x46d8c0` |
| Windows x86_64，DLL RVA | `0x197680` | `0x19b180` | `0x19def0` | `0x52cb0` |
| Android arm64 | `0x3e3ad0` | `0x3e6df0` | `0x3e995c` | `0x4a3c50` |
| macOS x86_64 | `0x188e20` | `0x18c970` | `0x190910` | `0x72660` |
| macOS arm64 | `0x8eb50` | `0x91bbc` | `0x95008` | `0x26a70` |

〔逐位〕从 `remote_dispatch_entries.tsv` 取上行 49 个、下行 33 个默认分支。以 `event_layout_truth.jsonl` 的完整 JSON 交给各端原版解码器，含非负首字的 `GameInfo`。Linux 时钟固定在 2026-01-01 00:00:00.123 UTC，其他库的 `Utc::now` 入口使用该次 Linux 生成的 12 字节时间。各端自己构造内层诊断。在标准输出入口复制参数，函数返回后用同一份库的 `format_inner` 格式化整行。82 行各自与 `remote_output_truth.jsonl` 对应行逐字节一致，含行号和换行。每份镜像单独复跑，macOS 2.0.53、2.0.54、2.0.57 六个额外切片只作历史对照。

〔观测〕每次标准输出后都在事件析构入口看到解码器的原缓冲地址与首字，恰好一次。Linux 落在 `0x3e6830`，Windows `0x1a2620`，Android `0x3eac9c`。macOS 从两侧共同调用的具名函数中取该实例。Windows 和 macOS 在解码前与分派结束后核对分配表，探针尚未重新格式化输出时已回到原集合。此处只检验这批有效事件。[§99](#99-网络诊断与格式化入口)中单独构造的首字探针仍跳过析构。

### 110.2 房主由哪个字段决定

〔观测〕按 `client_remote_dispatch_truth.jsonl` 中的 16 个房主场景构造空容器、队列和玩家管理器。通过原版 `add_module` 装入管理器，通过下行 13 号 `PlayerInfo` 写入共 33 条玩家记录。Linux 对应 `0x469f90` 和 `0x46d8c0`。Windows 由 `0x132a20` 调用玩家管理器构造器，`0x132a2b` 紧接着调 `0x4f370` 注册，`0x19defb` 查找。macOS 两个泛型入口都有类型名。

〔逐位〕每份镜像分别在无借用与已有一次共享借用时执行 16 次 `is_leader`。32 次返回值均与 Linux 夹具一致。每次比较调用前后的管理器和容器，包括强弱计数、借用字与表头。空表返回假，非空表取 `player_id → connection_id` 的最小无符号连接号。含多个玩家共用连接、玩家号与连接号混淆、零与 `u32::MAX` 的样本。Linux `0x3e59a8` 取桶内第二个 u32，`0x3e59dd` 作无符号比较。

〔观测〕上行有 12 个静态调用点通向 `is_leader`。另外独立复跑上面 16 个场景中 12 个结果为假的连接，每个各发一条 `LockRequest`。在只有玩家管理器的容器中，无须连接流或状态管理器即返回，队列长度不变。上行最后一个参数、`is_leader` 首参、玩家管理器 `get_module_wk` 首参的地址相同。两组 12 的统计单位不同。

〔观测〕空弱引用、无玩家管理器的容器、失效弱引用均在 `graphwar_remote_event_handler.rs:135:103` 进入 `unwrap_failed`。管理器已有写借用或共享借用计数达到上限，均在 `136:40` 进入 `panic_already_mutably_borrowed`。Linux `0x3e592d` 读取的 `RcInner +0x10` 是 `RefCell` 借用字。探针在 panic 入口停止，未比较展开过程。

〔推断〕这三个方法在 Rust 中用关联函数表达。实参形态仍允许其他等价源码写法，无法据此确定 `GraphwarRemoteEventHandler` 存在独立 8 字节实例。实时路径直接匹配 `GraphwarEvent` 并借用队列与模块弱引用。离线宿主移入 `re/scaffold/remote.rs`，逻辑编号映射位于 `re/scaffold/protocol.rs`。上行 25 种、下行 41 种专用处理的 Linux 证据范围分别见两份分派夹具。跨端对照未遍历每种专用处理的全部输入和管理器内部状态。

```bash
P=.reference/venv/bin/python
for t in remote_dispatch_audit remote_dispatch_oracle client_remote_dispatch_oracle remote_output_oracle module_container_oracle; do
    $P "tools/$t.py" --check
done
$P re/tools/remote_platforms.py --check --history
cargo test --offline --test remote_dispatch_truth --test client_remote_dispatch_truth --test remote_output_truth --test remote_manager_wiring --test input_delivery_truth
cargo test --offline --lib leader_tests
```

## 111. 各端事件解码与空值

### 111.1 线上字节与内存位置

〔逐位〕[四端检查](../tools/event_platforms.py)沿用[§29](#29-事件类型与内存布局)的输入与[原版输出](../fixtures/event_layout_truth.jsonl)。在 2.0.60 五份镜像和 macOS 2.0.53、54、57 各两份镜像中，每份都执行 `GraphwarEvent::deserialize`，成功时再执行 `serialize`。每份镜像对 74 个基准输入与 1,380 个变体合计接受 616 个，拒绝 838 个。接受与否、成功时的输出字节、基准事件的首字与 124 个字段位置一致。另三条无效输入含非 UTF-8。Windows 和 macOS 从 `_print` 截取参数，用各自的格式化函数重放。固定同一 UTC 时间后，失败日志逐字节吻合。没有调用桌面系统的控制台。

| 2.0.60 样本 | 解码 → 编码 | 解码失败首字 | 两处可选字符串为 `null` 时的首字 |
|---|---|---|---|
| Linux x86-64 | `0x5041b0 → 0x504500` | `0x800000000000004a` | `0x8000000000000000` |
| Android arm64 | `0x4691a4 → 0x46947c` | 同 Linux | 同 Linux |
| Windows x64，RVA | `0x1a78c0 → 0x1a7c10` | 同 Linux | 同 Linux |
| macOS x86-64 | `0xd6b80 → 0xd6e90` | `0xffffffffffffffff` | `0xffffffffffffffff` |
| macOS arm64 | `0x10c7b0 → 0x10ca60` | 同上 | 同上 |

〔观测〕可选字符串分别位于 `ConnectionRemoved.reason` 的 `+8` 和 `FunctionInfo.corrected_function` 的 `+32`。三个历史版本的两个架构均沿用表内 macOS 的编码。三处可选整数缺值时只检查四字节判别值 0。字段位置和线上 JSON 可以对照，内存里的空值编码须分平台核对。〔未知〕这些差异本身不能确定原作者给解码失败选用的 Rust 类型，也不能约束下一次编译的布局。

〔观测〕Windows 复跑 `FunctionModeInfo` 时，`+8` 与 `+52` 都碰巧随两个枚举值变化。将其中一处换成另一个样本的值，只有 `+8` 能令原版输出改变。[布局探针](../tools/event_layout_oracle.py)现在对枚举和布尔字段先用整个值域筛选，再将前两个值的候选字节双向互换，检查原版序列化结果。未比较填充字节和指针。

### 111.2 分派回归与取证工具

〔逐位〕七种枚举另有 28 个合法拼写对照。分别只改为 `Every5Units`、`ODE`、`Simultaneous`、`Infinite`、`Team3`、`SmokeEffect`、`Playing` 后，11 份原版均拒收，错误行号为 `graphwar_event.rs:1149`。每份镜像合计运行 1,492 个输入，成功 644 次、失败 848 次。补充样本可能与前组重合。

〔观测〕已删除接收手填字段、返回方法名列表的演示分派和七个手写枚举解析器。下行回归从事件字节进入同一个 `GraphwarRemoteEventHandler::handle_server_remote_event`，检查缺队伍时无点列、补齐后采用修正式、障碍到期前后的地图与队列。`handle_function_points_event` 的闭包归属与实际取样见[§77](#77-轨迹裁剪与计算确认)。`re/scaffold/protocol.rs` 中同名的 `WireEvent` 只描述字段表。回归断言本身不增加原版证据。

〔观测〕2.0.53 和 54 的 x86-64 Mach-O 中，`__DATA` 自 `0x7e2000` 起还有 `0x1000` 字节零填充，`__LINKEDIT` 的虚址比文件偏移大 `0x2000`。旧探针把文件从零连续写入，使 53 的 `std_detect` 缓存 `0x7e2088` 带入文件数据。失败路径的 `memrchr` 因此选择了模拟器不支持的 AVX2。现按 `LC_SEGMENT_64` 映射，缓存初值为零，原版自行选择 SSE2。其余六份镜像没有这一错位。历史结果只作为各自版本的观察。

```bash
P=.reference/venv/bin/python
$P re/tools/event_layout_oracle.py --check
$P re/tools/event_platforms.py --check --history
$P re/tools/function_sync_oracle.py --check
$P re/tools/remote_dispatch_oracle.py --check
$P re/tools/client_function_oracle.py --check
cargo test --offline --test event_layout_truth --test remote_dispatch_truth
cargo test --offline --features gdext-bindings --lib decoded_events_use_the_live_sampling
```

## 112. 本地开房与按帧收包

〔观测〕[按钮试验](../tools/host_buttons.py)从 Linux `GraphwarRootNode::process_button_pressed`（`0x3b0830`）进入。替代服务端启动、本机连接、切屏调用和 `fire_function` 的函数体，保留命令匹配、后端检查、连接处理器查找、入队和序列化。每次返回后复查后端、队列、模块容器和连接处理器的计数与借用字。31 次按钮处理均未进入 `GraphwarBackend::process`（`0x515dc0`）。

- 〔观测〕`create_game` 在 `0x3b1723` 跳至 `0x3b35e7`。`0x3b3612 → 0x5148a0` 收到端口，归还后端写借用后重新借用，`0x3b363a → 0x515590` 启动本机客户端。随后跳至 `0x3b226c` 再到 `0x3b425c` 收尾。未指定、显式 0、35245 和 65535 各一次。战役另有 `0x3b2bba` 等待玩家，见[战役的连接等待](16-client.md#106-战役的连接等待)。
- 〔逐位〕对没有客户端、有客户端但无连接号、已分配连接号 74 三种状态各跑六档 `add_bot_0` 至 `add_bot_5`。六个调用点见[等级与连接归属探针](../tools/add_bot_oracle.py)。只有最后一组写出 `NewBotRequest`，等级依次为 3、10、25、100、250、1000。三组都在归还后端借用后通过 `0x3b4257` 切到 `GameSetup`。`add_bot_6` 三次均落入 `0x514a10`，无切屏或入队。
- 〔观测〕`start_game` 与 `fire` 各跑上述三种状态。客户端存在即可在 `0x514a84` 入队 `GameStartRequest`，或在 `0x514acd` 转交函数文本副本。按钮处理不检查两队是否都有玩家。这里共核对六条加人和两条开局请求的完整 JSON。是否允许开局由服务端另行判断。

〔观测〕[双端场景对照](../tools/host_scene.py)使用隔离回环、真实服务端和 Godot 4.7.2 的 `GraphwarButton`。原版[12 次按键](../fixtures/host_scene_truth.jsonl)各记录信号发出后的第一帧和之后每次可见屏或玩家名单变化。状态的两部分为可见控件名、两队逐行的姓名是否非空。名单包含隐藏页面上的节点。单人点击开始后在 550 ms 的观测窗口内仍处于准备页。其余正向等待最长 5 秒。开发版和 Linux 一键构建玩家版均复现了 24 个状态。没有比较随机人名、端口或等待帧数，网络调度可能合并同帧抵达的更新。

〔观测〕旧复原端在三个按钮分支内额外轮询客户端，最多等待 250 ms。一次对照中原版开房首帧同时显示大厅和连接弹窗，旧版约 253 ms 后直接显示已填好姓名的准备页。现由普通帧处理，三次建房均先显示连接弹窗。加机器人时先关闭弹窗，再显示空白行，随后填名。确认退出对局与直接离开准备页都保留隐藏的行，下一次准备页显示时清掉。检查截图时要让显示器安全区域能容纳窗口，详见[本地房间的按钮与截图](16-client.md#113-本地房间的按钮与截图)。

```bash
P=.reference/venv/bin/python
$P re/tools/host_buttons.py --check
$P re/tools/add_bot_oracle.py --check --history
$P re/tools/screen_map_oracle.py --check
$P re/tools/server_lifetime_oracle.py --check
unshare --user --map-root-user --net bash -ec '
    ip link set lo up
    python3 re/tools/host_scene.py --check
    python3 re/tools/host_scene.py --check --client .gw2-build/client
'
```

## 113. 事件帧收发与错误传递

〔观测〕`re/tools/stream_buffer_oracle.py` 在原版中执行下表五个方法。Linux 使用 FDE 的半开区间。Windows 按 COFF 具名入口核对 RVA。macOS 的两个地址依次为 x86-64 与 arm64 的切片内地址。

| 方法 | Linux 2.0.60 | Android ARM64 | Windows RVA | macOS 2.0.60 |
|---|---|---|---|---|
| `GraphwarStreamBuffer::read_event` | `0x3d86a0..0x3d89dc` | `0x45c51c` | `0xe7860` | `0x1089c0 / 0xaa97c` |
| `GraphwarStreamBuffer::write_event` | `0x3d89e0..0x3d8fc9` | `0x45c818` | `0xe7c40` | `0x108bb0 / 0xaab78` |
| `GraphwarEvent::deserialize` | `0x5041b0..0x50442c` | `0x4691a4` | `0x1a78c0` | `0xd6b80 / 0x10c7b0` |
| `GraphwarEvent::make_new_connection_request_event` | `0x504430..0x5044fe` | `0x4693c0` | `0x1a7b40` | `0xd6dc0 / 0x10c9a4` |
| `GraphwarEvent::serialize` | `0x504500..0x504640` | `0x46947c` | `0x1a7c10` | `0xd6e90 / 0x10ca60` |

〔观测〕Linux 读入口有 3 处直接调用，写入口有 6 处，含 Broker 工作线程 `0x437ef8`。读入口在 `0x3d890e` 经槽 `0x9bafb0` 调解码，写入口在 `0x3d89f6` 经 `0x9bafb8` 调编码，连接处理器在 `0x459fa8` 经 `0x9bbd78` 构造握手。探针核对重定位正对照 `0x9bac98` 和三个槽各自的引用位置。

〔逐位〕2.0.60 五个映像构造的握手负载与 `protocol_live_frames.jsonl` 的 tag 4 相同，69 字节，帧头 `00 45`。历史 macOS 三版另按各自的 minor 检查。每个映像均从连续两帧中读取一帧，保留第二帧，再由原版编码写出。`event_layout_truth.jsonl` 的 74 条标记样本全部还原原帧。真实浮点数可能发生接收端舍入，范围见[发送字节与接收舍入](07-protocol.md#11-发送字节与接收舍入)。

〔观测〕11 个映像共用 `stream_buffer_truth.jsonl` 的 64 条读记录与 21 条写记录。逐次核对调用类型、请求长度、返回值、实际字节数和错误消息。边界包括一条 Tick 帧的全部前缀、空载荷、损坏的 JSON、未知事件、无效 UTF-8、读上限 4096 和写上限 65535 的两侧。短读写后发生错误时保留已经传输的字节数。只替换标准库传输原语，保留读满、写满和事件处理代码。用固定时间处理诊断输出。注入的是已经分类的 `io::ErrorKind`，未验证每个操作系统对原始错误码的转换。

〔观测〕Android `0x821a6c` 的错误名表将 3、13、35、37、40 分别映射为 `ConnectionReset`、`WouldBlock`、`Interrupted`、`UnexpectedEof`、`Other`。执行 macOS 的 `ErrorKind::fmt`，2.0.53/54 的 `Other` 为 40，2.0.57/60 为 41。各 Mac 样本中帧层空值首字为全 1，错误为全 1 减 1。其他三个平台分别为 `0x8000_0000_0000_004a` 和 `0x8000_0000_0000_004b`。

〔观测〕额外执行 Linux 的序列化失败分支。在派生编码入口 `0x504640` 返回一个受控的无附加载荷错误。外层 `0x504500` 先释放 128 字节的缓冲，向 24 字节返回区仅写首字，再释放 40 字节的错误对象。经过 `write_event` 时，底层写调用为零，返回 `Other` 与 `Failed to serialize event.`。〔未知〕尚无普通游戏事件自然触发此错误的样本。

〔推断〕两个编解码入口分别用 `Option<GraphwarEvent>`、`Option<Vec<u8>>`。传出空值的行为有证据，`Result<T, ()>` 也可以产生同样的失败表示。可排除把已释放的 serde 错误本身返回给调用者。帧层以 `io::Result` 保留读取错误，读写细节见[帧层语义](09-network.md#11-graphwarstreambuffer-帧层语义)。

〔观测〕本次 `global_triage.tsv` 把 3 个未定入口和先前误分到引擎、标准库的各 1 个入口改为 `entry:no-loc`。同一输入复算 `--no-entries` 的控制差为 631 行，其中 117 个独立实现代表。全局 `implemented` 为 543 个，含 426 条 F1、115 条 `entry:no-loc` 和 2 条 `entry:split-loc`。未改变 527 行分母、132 个 Android 源码组或 325 条 Linux 待查线索。

```bash
P=.reference/venv/bin/python
$P re/tools/stream_buffer_oracle.py --check --history
$P re/tools/event_platforms.py --check --history
$P re/tools/client_connection_oracle.py --check
$P re/tools/server_connection_oracle.py --check
$P re/tools/broker_events_oracle.py --check
cargo test --offline --test graphwar_stream_buffer --test graphwar_event --test server_broker_request_connection
```

## 114. 手动与列表入房

〔观测〕Windows 2.0.60 的 COFF 符号 `GraphwarRootNode::process_join_button_pressed` 对应 RVA `0x1d68a0`。`0x1d68bf` 调 `GraphwarBackend::start_client_to_remote_server`，后端借用冲突落在 `src/graphwar_root_node.rs:630:22`。各平台房间列表在接收地址的循环内直接调后端，同样落在 630:22。手动输入的按钮分支在解析成功后也直接调后端，借用位置为 398:34。

| 2.0.60 映像 | 手动 IP 调用点 | 列表调用点 | 后端入口 |
|---|---|---|---|
| Linux | `0x3b3333` | `0x4f923c` | `0x9baab0 → 0x5159a0` |
| Android | `0x3a9470` | `0x450d68` | `0x407b9c` |
| Windows RVA | `0x1d49e4` | `0x3d9cb` | `0x12fbe0` |
| macOS Intel | `0x11ef91` | `0x15b8bd` | `0x31590` |
| macOS ARM | `0x163288` | `0x1363f4` | `0x149968` |

〔逐位〕[调用点实验](../tools/join_buttons.py)从已解析或已接收地址开始，另跑 Windows 独立方法。截获后端实参时，根节点 `+0x1668` 指向分配块，借用计数为 −1，后端地址为块首加 24。IPv4 与含流标签和作用域的 IPv6 均原样交付 32 字节，返回后计数还原。预置只读或独占借用均在上表对应分支报错。〔推断〕列表分支是该方法的内联展开。没有把独立的 Windows 入口计成 Linux 函数。实验未执行后端内部逻辑。

〔观测〕[场景对照](../tools/join_scene.py)在独立回环网络中运行原版 Linux、开发版和玩家版。驱动实际按钮，记录每次按下时和可见控件改变时的同级节点及输入框内容，端口归一化。按下当场可见集合不变。手动路径依次保留大厅、IP 框和连接提示。Global 路径没有 IP 框。另见[客户端入房表现](16-client.md#114-入房时的弹窗)。

- 空串、缺端口、地址前或后多一个空格，各等六帧均无连接。合法地址可取消。
- 拒绝连接和明确下发 `ConnectionRemoved` 分别出现默认英文提示和 `No entry`。两者均保留底下三层，确认后只见大厅。
- 收到请求、尚未下发连接号时关闭对端，观察二十帧仍显示连接提示，随后主动取消。〔未知〕本实验不能判断更长时间内是否超时。
- 手动和 Global 两条成功路径都将 `GameStateInfo(Setup)` 的末字节扣留八帧。两边都在补齐后才切换准备页，离开又回到大厅。这是有意构造的单帧输入，完整握手另见[连接状态机](09-network.md#31-graphwarclientconnectionhandler)。

〔逐位〕五次收到请求的场景都得到 `00 45` 与相同的 69 字节 `NewConnectionRequest`。Global 另收到 `00 35` 与 53 字节 `VersionInfo`。〔观测〕Linux 目录读取 `0x3e5b38` 在 `0x3e5bae` 区分 `WouldBlock`，硬错误分支经过 `0x3e5bf4` 取时钟，`0x3e5c6c` 打印。直连和取址成功后断开目录端，标准输出均见 `src/server_broker_request_connection.rs:100 - Failed to read tcp_stream. Connection Lost`，HTTP 日志均无此行。

```bash
.reference/venv/bin/python re/tools/join_buttons.py --check
unshare --user --map-root-user --net bash -ec '
  ip link set lo up
  for d in client .gw2-build/client; do
    python3 re/tools/join_scene.py --check --client "$d"
    python3 re/tools/broker_scene.py --check --client "$d"
  done'
```

## 115. 时钟查询和空值表示

〔观测〕Linux 两个入口的 panic 位置均来自标准库 `time.rs`。直接调用、跨端具名入口和[可执行对照](../tools/tick_platforms.py)将它们归回 `GraphwarTickHandler`。全局表新增两个 `entry:no-loc`，不改变 527 行或 F1。

| 方法 | Linux FDE，右端开区间 | Linux 调用点 | Android | Windows RVA | macOS Intel / ARM |
|---|---|---|---|---|---|
| `get_time_to_tick` | `0x519450..0x519529` | 服务端 `0x451ba3`、`0x4524da`，客户端 `0x518484` | `0x40b298` | `0x134170` | `0x17cf20` / `0x83aa4` |
| `get_fractional_tick` | `0x519530..0x519625` | 实体 `0x4b2e10`，平面 `0x4b631a` | `0x40b3bc` | `0x134260` | `0x17d000` / `0x83ba8` |

〔逐位〕[53 组输入](../fixtures/tick_getters.jsonl)分别在实时读钟和冻结状态执行。Linux、Windows、Android 2.0.60 与 macOS 四个版本各两种架构的等待时长、空值、小数刻 `f64` 位型及溢出消息一致。保留各自的 `Instant` 减法，固定 `Instant::now` 与 Windows 计数器频率，异常截在 `expect_failed`。不比较空值中无定义的秒寄存器。〔未知〕系统时钟实际分辨率及调度延迟。

- 〔观测〕Linux `0x51945f` 和 `0x51953f` 在 `+0x28` 为十亿时读钟。Android、Windows 同值。macOS Intel `0x17cf2c` 与 ARM `0x83ab8` 等处使用 `0xffffffff`。等待结果为空时各自也返回对应标记。〔推断〕源码分别使用 `Option<Instant>` 和 `Option<Duration>`。保留枚举语义，避免依赖某一构建的寄存器编码。
- 〔逐位〕等待量为已累计时长加 16,666,666 ns 再对当前相对时间做 `checked_sub`。相等得到 `Some(Duration::ZERO)`，多 1 ns 得到 `None`。Windows 独立方法 `should_tick` 在 `0x1340b4` 调前者，`0x1340bf` 的 `sete` 只在空值时为真。客户端追赶与服务端休眠见[客户端循环 §48](16-client.md)和[服务端循环](09-network.md#25-服务端时钟与控制命令)。
- 〔逐位〕小数刻按 `current_tick + ((now − base) − elapsed).as_secs_f64() / 0.016666666` 求值。先算 `Instant` 差，早于基准时得零。再减累计 `Duration`，不足时触发溢出。常量在 `0x19f7f8`，位型为 `0x3f911111059d0921`。整刻仍为 0、恰处在第一拍边界时，此值已为 1.0。
- 〔观测〕Windows `toggle_pause`（RVA `0x134110`）将当前时间写入空槽，恢复时把暂停时长加到基准并清除冻结值。`sync_to_now`（`0x1340d0`）用当前时间减累计时长重设基准。冻结时在 `0x1340fc` 再读一次时钟刷新冻结值。实验给第二次读钟多加 37 ns，两个字段能区分两次采样。三种 Windows 独立方法未另计 Linux 入口。

```bash
.reference/venv/bin/python re/tools/tick_platforms.py --check --history
.reference/venv/bin/python re/tools/game_client_oracle.py --check
.reference/venv/bin/python re/tools/server_loop_oracle.py --check
cargo test --offline --lib running_and_frozen_clocks_match_original_durations_and_fractional_bits
```

## 116. 随机障碍与正态分布

〔观测〕Linux 2.0.60 的 `GraphwarLevelGenerator::generate_terrain` 在 `0x466c80` 调用 `GraphwarObstacleManager::generate_obstacles`。后者独立覆盖 `0x3f1e50..0x3f20e8`，先清图，按数量下限逐个生成并发布。Android `0x425d68` 与 `0x425db0` 装入两组参数 `[15, 7]`、`[2.6, 1.6]`。`0x425d80` 和 `0x425e4c` 调 `0x43b9d4`，符号给出 `rand_distr::normal::Normal<F>` 的 `Distribution<F>::sample`。Windows 同一分布调用位于 RVA `0x1041f3` 与 `0x1042d1`，入口 `0x49ba0`，实参依次是均值和标准差。Linux `0x3f1e7d` 与 `0x3f1f66` 调 `0x4625b0` 后在调用方乘、加。

| 系统和版本 | 地形入口 | 散布入口或所在路径 |
|---|---|---|
| Linux 2.0.60 | `0x466c40` | `0x3f1e50` |
| Android 2.0.60 | `0x3dc164` | `0x425d30` |
| Windows 2.0.60 RVA | `0xd7750` | `0x104170` |
| macOS 2.0.53 Intel / ARM | `0xc81c0` / `0xcbfbc` | `0x46a10` / `0x4b8e0` |
| macOS 2.0.54 Intel / ARM | `0x3ac70` / `0x39490` | `0xa0ad0` / `0x1329e4` |
| macOS 2.0.57 Intel / ARM | `0x126060` / `0xc923c` | 地形函数内直接清图、采样和添加障碍 |
| macOS 2.0.60 Intel / ARM | `0x17eab0` / `0x855c4` | 地形函数内直接清图、采样和添加障碍 |

〔逐位〕[跨平台探针](../tools/scatter_platforms.py)从地形入口执行，替换模块查找、线程随机缓冲区，截获清图和添加障碍的参数。保留弱引用释放、独占借用、分布采样、数量截断以及半径下限。11 份映像的[七条随机流](../fixtures/scatter_truth.jsonl)逐项相同。跳过捕获流最前方三个字，原版消费 40 个 `u64`，复现已发布的 13 组坐标和半径。另有非正数量、下限抬高、恰等下限、两侧尾部和拒绝重采。每次取数量，以及每个圆的半径、横坐标、纵坐标，各自取得和释放一次 `ThreadRng`。尾部与拒绝重采在同一句柄内继续取字。网格和队列由 `obstacle_manager_oracle.py` 单独执行。数学函数统一使用宿主 `exp/log`，未覆盖不同系统数学库的舍入。

〔逐位〕[采样探针](../tools/normal_oracle.py)先用 `Cargo.lock` 校验本地 `rand_distr-0.4.3.crate`，再从中读取 `ZIG_NORM_X` 和 `ZIG_NORM_F`。各 257 个 `f64` 与 Linux `0x25b428`、`0x25ac20` 相同，在其余十份映像各出现一次。Linux 原版 1,035 条采样路径的结果位型及耗字数与该版本吻合。〔未知〕发行包实际使用的补丁版本。复原端选择 `0.4.3`，删除项目内重复的常量表，通过 `_scaffold::rng::WordRng` 注入指定的随机字。当前散布方法仍显式接收字流，原版在函数内取线程随机句柄。全局表仅将 Linux 散布起点从邻居传播候选改为 `entry:no-loc`。

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$CARGO_HOME/target
P=.reference/venv/bin/python
$P re/tools/scatter_platforms.py --check --history
$P re/tools/normal_oracle.py --check
$P re/tools/obstacle_manager_oracle.py --check
$P re/tools/level_generator_oracle.py --check
python3 re/tools/predict_obstacles.py --check
cargo test --locked --offline --test normal_truth --test level_generation_flow_truth --test obstacle_manager_truth
```

## 117. 回合状态与退出确认框

〔观测〕本地房间测试有一次在点击 `ask_exit_play` 后先看到 `PlayScreen + ConfirmPlayExitPopUp`，随后在按键后约 40 ms 只剩 `PlayScreen`。下一次按 `exit_play` 时已经找不到可见的确认按钮。该次仅记录了画面，无法由时间确定当时收到的事件。

〔观测〕Linux `GraphwarRootNode::process` 在 `0x3a6c0d` 读上一状态。相等时跳到 `0x3a8a10`。跳表 `0x1bd7e8` 的当前状态 `2..=5` 共用 `0x3a71bc`。上一状态在 `0..=7` 时按 `0x83` 逐位检查，命中 `Connecting`、`Setup`、`Disconnected` 便在 `0x3a7bed` 调 `show_screen("PlayScreen")`。未命中或上一状态为空时，`0x3a7d73` 只放行模式 `4`（回放）。两条路径汇合后在 `0x3a8a09` 写回新状态。此前复原端用 `prev.is_some()`，把普通回合内的切换也送进了关掉其他可见控件的 `show_screen`。

〔逐位〕[状态探针](../tools/match_screen.py)先执行各自的无客户端分支，Linux `0x3a6e7b`、Windows RVA `0x1c72fb`、Android `0x39db4c` 写入 `8`，macOS 两架构四版均写入 `0xff`。macOS 2.0.53 与 54 的上一状态在 `+0x16d1`，57 在 `+0x1701`，60 在 `+0x1705`。对齐空值语义后，十一份映像的[五种模式 × 九种上一状态 × 四种当前状态](../fixtures/match_screen_truth.jsonl)逐项相符，每份 80 次调用、100 次跳过，最终模式、状态字节全部吻合。探针从读取上一状态进入，广告持有者置空，截获屏幕名和调用次数。未执行引擎绘制或把不可达组合计作游玩样本。

〔观测〕[隔离房间](../tools/input_room_live.gd)通过 `multiplayer` 和 IP 加入按钮进入本机模拟房间。从等待函数打开退出提示，依次发计算、同步、执行、等待四条状态，逐次跟随不同的士兵纵坐标，以函数 `6` 的偏移栏文字确认该组已送达。原版和修复后的 Linux 客户端在五个采样点上都同时显示对局屏和确认框，收到 `Setup` 后显示房间并隐藏二者。旧版 `e50d016` 在首条计算状态后丢失确认框。采样点之间没有连续逐帧对比。

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$CARGO_HOME/target
.reference/venv/bin/python re/tools/match_screen.py --check --history
cargo test --offline --test root_foundation_truth
# 先部署开发库或准备一键构建玩家版。隔离回环内运行。
unshare --user --map-root-user --net bash -ec '
    ip link set lo up
    python3 re/tools/input_room_live.py --check
    python3 re/tools/host_scene.py --check
    python3 re/tools/input_room_live.py --check --client .gw2-build/client
'
```

## 118. 对局状态与胜负类型

### 118.1 同一个阶段枚举

〔观测〕Android 2.0.60 的 `0x4a52f4`、`0x4a53e8` 和 `0x4b0a28` 分别给出 `graphwar_game_state_manager::GraphwarGameState` 的 serde 序列化、反序列化和字段访问器。Linux `0x46f020` 经 `0x1c17c0` 跳表输出，`0x46f0c0` 与 `0x47a930` 解析，`0x9586d0` 起八项由 `Connecting` 到 `Disconnected`。房间信息、事件、根节点、回放与管理器共用这一个类型。旧的 `turnstate::GameState` 和根节点路径均重导出它。纯离线判据转入 `re/scaffold/turnstate.rs`。

〔观测〕Android 和 Mac 均留有同模块 `GraphwarGameResult` 类型名。Android `0x4b07a0` 的 `expecting` 被多种类型共享。〔推断〕复原采用 `Option<GraphwarGameResult>`，三个有值分支暂名 `Team1`、`Team2`、`Draw`。〔未知〕原始变体拼写、字段声明及 serde 名称。共享入口和内存字节不足以裁定这些问题。

### 118.2 发布先于状态分支

〔观测〕执行 Linux `0x4780c0`、Android `0x4ae398`、Windows RVA `0x5d1b0` 与 Mac 四版双架构同名方法。每份映像取 `state_callbacks_truth.jsonl` 实际管理器的 16 行，四种存活组合乘以无上限、0、6、`u32::MAX`，逐个调用八个阶段。另执行各自 `start_game` 中的结果复位指令（Linux `0x46f761`，Android `0x4a5be8`，Windows RVA `0x54e69`，当代 Mac 地址见 §91）。替代边界限于队列、队伍查询、回合模块取用与向量释放等外部调用。此实验没有在十一份映像上各跑一整局。

- 〔逐位〕Linux `0x4780cc` 写数据 +288，`0x478111` 发布事件。入队处的首字为 `(1 << 63) | 30`，+8 为新阶段。此时 +287 结果与 +72 向量仍是进入前的值，查询时队列借用已归还。
- 〔观测〕仅阶段 2、4 取回合模块及其当前士兵（Linux `0x46ce20`、`0x463460`）。受控向量从 `[9,9,10]` 整体换为 `[27]`，旧分配释放一次，大小 12、对齐 4。其余阶段不动该向量。
- 〔逐位〕阶段 6 在 `0x478136` 调 `0x473520`，`0x478236` 写结果。单方存活分别为 0、1，均死亡为 2。双方均存活时，有上限（含 0）为 1，无上限为 2。复位未决值在 ELF 与 PE 为 3，Mach-O 为 `0xff`。只在诊断和跨构建对照中归一化未决值。

### 118.3 未决结果与平局

〔观测〕Linux `update_end_game_pop_up` 从 `0x3da2e9` 读取含 Rc 头的 +311。`0x1bea50` 四项分别指向 `0x3da305`、`0x3da352`、`0x3da39b`、`0x3daea6`。结果未决时走归还借用、减引用和 `0x3daecf` 返回。其余分支在 `0x3da47b` 前各写两次文字。替代 Godot 向上转型与 `0x3ec410` 文字调用，四种结果乘以四个本地标记，记录到 `fixtures/game_result_labels.jsonl`，保留空串与原文 `YOU lOST` 中的小写 l。只覆盖这段标签调用和未决返回路径。图标资源的完整选择过程另验。

〔观测〕复原端此前将未决值落入平局分支。现在接收类型化结果，未决直接返回。`tests/play_screen_slice1_truth.rs` 检查标签顺序与无写入分支，`client/tools/selftest.gd` 从胜利横幅切入未决，检查两条标签及图标未被改动。两者均属回归检查。

```bash
.reference/venv/bin/python re/tools/state_callbacks_oracle.py --check
.reference/venv/bin/python re/tools/game_state_platforms.py --check --history
.reference/venv/bin/python re/tools/match_screen.py --check --history
.reference/venv/bin/python re/tools/check_save_level_oracle.py --check
python3 re/tools/wire_enums.py --verify
python3 re/tools/test_wire_enums.py
```

`wire_enums.py` 需要 Linux x86_64 ELF。自动发现先检查 ELF 头，显式传入其他架构会报错。`re/tools/struct_audit.py` 的字段类型比对按完整末级类型名进行，避免较短名称误匹配。

## 119. 随机候选与中缀转换

〔观测〕Windows 2.0.60 的 COFF 还保留两处完整入口。下表中的地址为 RVA。Linux、Android 和 Windows 的调用点由指令与原版执行分别核对。

| 方法 | Windows | 对照 |
|---|---|---|
| `FunctionRandomizer::create_random_function` | `0x307e0` 从引用读取模式，`0x307f7 → 0x30490` 生成一段，`0x30806 → 0x2f580` 调整，`0x30831 → 0x2fba0` 微调 | Linux 三步为 `0x4ef020 / 0x4ee0e0 / 0x4ee720`，Android 为 `0x448160 / 0x447390 / 0x4478bc` |
| `PolishNotationConverter::to_polish_notation` | `0x546c0` 在栈上放输入与输出两个向量，`0x546f4` 分流空输入，`0x54703 → 0x543c0` 递归，`0x5471b..0x54734` 按输入容量释放 | `MathFunction::new` 在 Windows `0x2f18e`、Linux `0x4edd1f`、Android `0x4471b4` 直接调用各自递归体 |

〔观测〕在 Linux、Android、Windows 和 macOS 四版双架构共 11 份映像中，分别取 `calculate_functions` 与 `calculate_functions_old` 的直接调用，只看目标为上述三个阶段的指令。按地址排序，前者出现四组、后者两组。Linux 各组首条调用在 `0x51b90f / 0x51c3f6 / 0x51c731 / 0x51c9eb` 和 `0x51d185 / 0x51df27`。Windows 依次为 `0x137efd / 0x1389af / 0x138d6f / 0x139029` 和 `0x139784 / 0x13a476`。这些是静态位置，单次搜索执行哪些位置还取决于输入和分支。

〔逐位〕用 `00 01 … 1f` 作为连续 ChaCha12 流的种子，在普通与微分方程模式间交替 512 次。Linux 用原版随机流初始化，其他映像提供等价的线程句柄和初始状态。Windows 直接执行完整入口并在下一步读取前截取中间值。其他端按顺序调用原版三步，每步对照词元判别值、常数位型和累计耗用的 `u32` 数。11 份映像全部相同，其中 16 次初始段为空，最终消耗 12,196 个字。[夹具](../fixtures/function_creation_truth.jsonl)保存各轮最终值与游标。测试共用一条流，避免每轮重置掩盖多取或漏取的随机数。〔推断〕复原用 `MathFunction` 接住 24 字节的返回值，用额外的随机流参数支持受控输入。返回类型的源码拼法、发布环境的系统熵和不同系统数学库的所有输入结果仍〔未知〕。此处 macOS 的外部 `exp / log` 使用宿主数学库。

〔逐位〕取 [解析阶段夹具](../fixtures/math_function_truth.jsonl) 的 81 条中缀序列，以容量 `n` 和 `n + 3` 各执行一次 Windows 完整转换。158 次进入递归，首区间均为闭区间 `[0, n−1]`，初始输出为 `(cap, ptr, len) = (0, 8, 0)`。4 次空输入均跳过递归。162 份输出按词元与常数位型全部相同。分配记录同时检查了所有有容量的输入按 `cap × 16` 字节、对齐 8 释放，包括长度为零的两次预留。

```bash
.reference/venv/bin/python re/tools/function_creation.py --history --check
cargo test --offline create_random_function_matches_tokens_and_continuous_word_cursor
cargo test --offline --test misc_modules
```

## 120. Windows 函数与回放点列

〔逐位〕在 Wine 11.23 下用同一进程内的原版 Windows x64 DLL 和复原端执行。§41 的两种 x87 控制字各再测 30,106 个算子输入，两组均逐位吻合。另以 `re/tools/windows_path_probe.py` 对照 70 组求值、104 组化简和 224 条采样轨迹。求值、所有坐标及化简的游标、词元序列和常数位型一致。H14 的 `sin(1e300)` 使用 Windows 原版的 `bfe52ec076f4df9b`，与 Linux 的 `bfea2c16b010e385` 不同。

〔观测〕完整原始缓冲区仍有三条差异。J03、J08 的部分非数字词元在第二个字保留 `4`，K01 的 `ADD` 在同处保留 `401e000000000000`，探针经 `Token::value` 导出为零。默认严格比较报告这三条并返回失败，`--check-fields` 仍打印原始差异，同时按探针字段独立核对。仅后者通过时不能覆盖历史夹具。原生 Windows 采样记录与本机 Wine 中的原版还有 7 条 `tan` 轨迹、56 个坐标分量不同，数据行从零编号为 `208/209/210/211/215/219/223`。见 [C-12](CONFLICTS.md)。

〔观测〕按 §28 的输入投影，每条记录独立提交此前的队伍、模式、函数，再提交原文中的 `FunctionPoints`。Windows 测试装载前核对 §41 的 DLL 指纹，`0x1325d0` 创建离线客户端，`0x53700` 取函数管理器。`0x1a78c0` 解码，`0x130fc0 / 0x1314c0` 入队并推进，检查两队列已空。表在 `Arc + 24`，`0xd9505` 使用单字节锁，另查毒化标记。`0xd95b7` 对应桶宽 120。新函数信息提交后点列必须为空。点列事件还检查原版解出的所有者和 `end_x` 位型。控制组只将解码后的 `end_x` 换成最接近十进制原文的浮点数。

| 对照环境 | 原始投影条数 | 总点数 | 与同环境原版逐字节相同的点列字节 | 改用原文时端点位型不同 / 原点列更短 |
|---|---:|---:|---:|---:|
| 本机 Linux | 1,291 | 8,069,269 | 129,108,304 | 101 / 17 |
| Wine 下 Windows x64 | 1,291 | 8,069,266 | 129,108,256 | 101 / 17 |

〔逐位〕Windows 还直接比较 101 条控制组点列的全部字节。本机 Linux 与 Wine 之间有 548 条的点数或 CRC 不同，只有 `1782763618` 第 212 条（零起，所有者 6529）改变了点数，Linux 为 5,400，Wine 为 5,397。Windows 11 复跑以及两份 PE 点列间的直接比较见 [验证 §137](06-verification.md#137-windows-11-与-wine-的同机数值对照)。Linux 仍逐条断言原始归档计数与 CRC。Windows 只用它们报告跨环境差异，验收直接比较本次原版 DLL 的每个坐标字节。此项只考察接收端的函数投影，不含整局碰撞结算，也无法据此认定录像的生成平台。§65 末尾两发的回放编号与本例不同。

按[跨平台构建](18-build.md)准备编译器与原版运行库。`PY_WIN` 指向 Windows Python，`GAME_DLL` 指向原版 DLL，与其运行库同目录。Wine 使用能访问工程目录的盘符，测试可执行文件使用本次 Cargo 输出的确切路径。回放测试只保留一个离线客户端及模块句柄到测试进程退出，避免跨分配器析构。

```bash
GW2_ORACLE_PYTHON="$PWD/.reference/venv/bin/python" cargo test --release --offline --test replay_function_truth -- --nocapture
python3 re/tools/test_windows_path_probe.py
wine "$PY_WIN" -I re/tools/windows_path_probe.py --original "$GAME_DLL" \
  --candidate "$WIN/windows_path_probe.dll" --check-fields
cargo test --offline --locked --release --features player-build --target x86_64-pc-windows-gnu \
  --test function_token_truth --test replay_function_truth --no-run
wine "$FUNCTION_TEST" --include-ignored --test-threads=1 --nocapture
wine "$REPLAY_TEST" --include-ignored --test-threads=1 --nocapture
```

## 121. Windows 电脑玩家的搜索与常数

〔观测〕Windows x64 2.0.60 的 `computer_function_thread` 在 `0x5f060`。`0x5f0ea` 调 `0x13b0f0` 构造进化器，`0x5f0fd` 检查模式。普通分支 `0x5f180 → 0x137a50`，微分方程分支 `0x5f138 → 0x139660`，两路到 `0x5f194 → 0x107660` 发送。前者传入代数、槽数、每槽个体数和旧种群，后者省去每槽个体数。两者把玩家和士兵分别放入 `r8d`、`r9d`。`score_function` 在 `0x136e10`。普通分支五个评分返回地址为 `0x138275/0x13867b/0x138976/0x138d36/0x138ff0`，旧分支三个为 `0x139eee/0x13a766/0x13a253`。

[Windows 执行器](../tools/windows_evolution.py)与 [Linux 执行器](../tools/evolution_search_oracle.py)共用[输入](../fixtures/evolution_search_truth.jsonl)。按以下范围分别验收。

- 〔观测〕Windows 的模拟执行从线程入口到发送函数入口为止。给定五个共享数据表、位图、旧种群和种子，原版 `0x67c80` 先取走用于名字的一个 `u64`。提供确定的哈希键、线程随机流和 `Instant::now / elapsed`。在原版评分函数入口读表达式、步长与随机游标，返回时读分数、距离、命中数和结果项累计计数（`esi`）。正则解析 `0x2ead0`、化简 `0x2ce80`、求值 `0x2cbd0` 和采样 `0x11d000` 在同一指纹的 DLL 内直接执行，避免以模拟器的超越函数充当真值。没有加载复原端代码。
- 〔逐位〕另用原版 DLL 在 CPU 上直接调用构造器与两套完整搜索方法。26 个不依赖指定时间的输入，每种精度各返回 124 个个体。全部词元、常数位、评分字段和最终随机游标均与上面的模拟执行相同。原版自行分配并消费输入，测试进程退出时回收仍持有的资源。固定随机流仅作用于该独立进程的工作线程，调用后恢复。
- 〔观测〕另 4 例由模拟时钟提供两种模式的边界。代首恰好 25 秒还执行，25 秒加 1 纳秒就退出。它们贡献另外 8 个个体。未用实际等待代替精确边界，也未运行 Windows 的通道接收。下游 34 组管理器交付仍据 [Linux 记录](../fixtures/worker_delivery_truth.jsonl)核对。
- 〔逐位〕在本机 Wine 11.23，两种精度相对 Linux 本机结果（含原版 CPU 复核过的一处 NaN 符号）均有相同的 30 组时钟读取、1,252 次评分顺序、步长、评分四字段、随机耗用和 132 个输出的次序。词元种类都一致。下表按每种设置各执行一遍统计。

| x87 控制字 | 评分表达式不同 | 其中常数位型不同 | 发送时个体不同 | 发送时常数位型不同 |
|---|---:|---:|---:|---:|
| `0x027f`（53 位） | 56 | 72 | 3 | 3 |
| `0x037f`（64 位） | 25 | 25 | 0 | 0 |

〔逐位〕只切换原版的 x87 精度，31 条评分表达式中有 47 个常数变化。`first_tier` 发送的下标 0、2、4 的常数在两种精度下分别为 `418af08282675908` 和 `418af08282675909`。用 `0x037f` 仍与 Linux 不同的 25 个输入值中，24 个只差 NaN 符号，另一处是 `three_rounds` 下标 16 的偏移。〔未知〕具体 Windows 主机和运行库能否重现全部常数，见 [C-12](CONFLICTS.md)。客户端不改调用方精度。测试在每种设置结束后恢复原控制字。

[差异表](../fixtures/windows_evolution_deltas.jsonl)只存变化的常数。每条记录依次为评分或输出序号、词元序号、Linux CPU、Windows `0x027f`、Windows `0x037f` 的位型。下标从零起。脚本先独立执行两次原版，检查全部非差异字段，再与归档比较。Rust 在 Linux 也校验差异表的基值，在 Windows 切换两种精度并逐字段断言。

在仓库根目录用带 `unicorn 2.1.4` 的 Windows x64 Python 执行。模拟侧按约定读取 `.reference/windows/graphwarrust-2.0.60.dll`，CPU 侧由 `--original` 指向运行库齐全的同指纹 DLL。辅助 DLL 只读写当前线程的浮点控制字。以下为交叉构建与 Wine 示例，`AI_TEST` 使用 Cargo 实际打印的可执行文件路径。

```bash
.reference/venv/bin/python re/tools/evolutionator_oracle.py --check
.reference/venv/bin/python re/tools/evolution_search_oracle.py --check
.reference/venv/bin/python re/tools/worker_delivery_oracle.py --check
cargo test --offline --test evolution_search_truth
rustc --edition=2021 --target x86_64-pc-windows-gnu --crate-type=cdylib -O \
  re/tests/support/windows_x87.rs -o "$WIN/windows_x87.dll"
wine "$PY_WIN" -I re/tools/windows_evolution.py --check --original "$GAME_DLL" --x87 "$WIN/windows_x87.dll"
cargo test --release --locked --offline --features player-build --target x86_64-pc-windows-gnu \
  --test evolution_search_truth --no-run
wine "$AI_TEST" --test-threads=1
```

## 122. 玩家资料与外观查询

〔观测〕Windows 2.0.60 COFF 保留以下七个查询入口。用发行版的写入、覆盖、移除方法建立状态，再把查询结果与实际桶地址、字节和分配记录比较。表内引用的生命周期及源码签名属推断。

| Windows RVA | 入口 | 命中时的结果 | 命中 / 缺项 |
|---|---|---|---|
| `0x1028b0` / `0x1027d0` / `0x1025e0` | `get_{skin,face,hat}_graphics` | 各自表中桶首 +8 的字符串地址 | 62 / 280 |
| `0x4d320` | `get_color` | 桶首 +4 的颜色地址 | 17 / 43 |
| `0x11c560` | `get_rank` | 有效标志及 u32 值，缺项忽略数据寄存器 | 23 / 67 |
| `0x1738c0` | `get_name` | 独立 String，空名仍命中 | 20 / 16 |
| `0x136620` | `is_local_player` | AL 中的成员标志 | 9 / 11 |

〔逐位〕Windows 对照 [外观同步夹具](../fixtures/appearance_sync_truth.jsonl) 44 步、45 个事件的载荷和表状态，与 Linux、Android 和八份 Mac 映像一致。548 次查询是 Windows 单侧检查。名字表使用种子 11、22，原版哈希入口 `0x664f0` 算出 35 和 63 在 32 桶表中起始桶和控制字节都相同。覆盖其一、删除另一项，还核对了包含零字节的 UTF-8、空串与缺项。非空复制检查独立分配和字节，缺名只检查返回区首字的最高位哨兵。对本地列表 `[17,0,17,u32::MAX,17]` 先删缺项，再删 17，原版保留其余 ID 的相对顺序。

〔观测〕角色外观使用实体 ID。皮肤和脸部同时存在 `bot_0`，分别在两张表中解析为不同路径。原版 Android 两个哈希种子各执行 216 次加载器查询，Windows 执行 295 次。Godot 句柄使用替身，证据限于键、路径与取值。Linux 函数起点数不因 Windows 方法名增加而改变。

```bash
PY=.reference/venv/bin/python
$PY re/tools/appearance_sync.py --check
$PY re/tools/appearance_queries.py
$PY re/tools/manager_constructor_oracle.py --check
$PY re/tools/local_player_oracle.py --check
$PY re/tools/resource_oracle.py --check
$PY re/tools/windows_resource_check.py --check
cargo test --offline --test appearance_sync_truth --test graphwar_graphics_manager
```

## 123. 玩家、士兵、靶子与特效的创建和查询

〔观测〕Windows 2.0.60 COFF 把接受已有 ID 和从进程计数器取号的入口分开。下表是相对 PE 映像基址的 RVA。相同地址保留各自的原版方法名。

| 管理器 | 传入编号 | 新建并返回编号 | 查询 |
|---|---|---|---|
| Player | `add_player 0x11c710` | `add_new_player 0x11c790` | `get_player_connection_id 0x11c560`、`get_all_players 0x11c820`、`get_num_players 0x11c860`、`get_leader_connection_id 0x11c9a0`、`is_player 0x11cf30` |
| Soldier | `add_soldier 0x120ad0` | `add_new_soldier 0x120b50` | `get_soldier_owner 0x11c560`、`get_all_soldiers 0x11c820` |
| Target | `add_target 0x136120` | `add_new_target 0x136190` | `get_all_targets 0x136210` |
| Effect | `add_effect 0x190270` | `add_new_effect 0x190520` | `get_effect 0x190440` |

〔逐位〕原版 `GraphwarIdMaker::get_unique_id::CURRENT_ID` 位于 `0x14b7a70`，初值 1。四种新建入口各取一次旧值，按 u32 回绕。显式编号写入不消耗新号。[四组记录](../fixtures/manager_identity_truth.jsonl)用初值 1、`u32::MAX-1`、`u32::MAX` 和 0 驱动同一批操作。后三种是模拟器内人工设置的边界。每组 23 行状态依次保存下一编号、玩家数、房主连接号与队列长度。20 条事件只记有效字段，坐标用 f64 原始位型，连接移除另查 `reason=None`。原表预置 32 个空桶，事件队列从第 30 槽开始，跨尾写入。记录不含分配器地址、填充区或无效分支的数据。

〔观测〕重复登记靶子仍发 `TargetInfo`，重复指定玩家号只覆盖连接并发 `PlayerInfo`。`0x11cc50` 处理移除时，只有确实删除且该连接已无玩家才发 `ConnectionRemoved`。房主查询用 `0x11ca29..0x11ca2c` 的无符号比较取最小连接号，空表无值。探针让 35、63 都属于连接 7，另外三条连接为 0、`0x80000000`、`0xffffffff`。删掉连接 0 的唯一玩家后轮到 7，接着删除 35、再次删除 35 都保留 7，删掉 63 后轮到 `0x80000000`。本地权限另见[准备页实测](#74-准备页的房主聊天与房名)。

〔观测〕三个 `get_all_*` 返回 40 字节的表迭代器状态，核对控制区、下一组指针、终点、首组位图和剩余条数。八份 Mac 映像的两条回合初始化路径和 `remove_all_players` 的收集器含 `Map<Keys<u32,u32>,_>`，见 [Linux 与 Android 调用点](../fixtures/turn_sites.tsv)。〔推断〕复原端让玩家、士兵返回键迭代器，靶子返回集合迭代器。仅凭同形机器码无法判定每条源码签名或迭代器适配器的书写位置。`get_effect` 命中时返回桶首 +8，缺项返回空指针。Windows 的独立方法数不加进 Linux 入口分母。

```bash
PY=.reference/venv/bin/python
$PY re/tools/manager_identity.py --check
$PY re/tools/id_maker_oracle.py --check
$PY re/tools/turn_initialization_oracle.py --check
$PY re/tools/owner_sync.py --check
cargo test --offline --test manager_identity_truth --test id_maker_truth --test owner_sync_truth
```

## 124. 准备页请求的状态检查与模式切换

〔观测〕连接权限由消息分派判断。通过后，状态管理器从自身 `+0x120` 读状态。Windows 下列三个入口仅在值为 1（Setup）时尾跳。Linux 和 Android 的分派里直接从 `Rc` 分配的 `+0x138` 读取。表内地址分别列出检查和后续调用点，Windows 列的第二个地址是目标方法。

| 请求 | Windows RVA | Linux | Android |
|---|---|---|---|
| `request_start_game` | `0x590b0 → 0x59730` | `0x3dfc1b → 0x3dfc30` | `0x3e45d4 → 0x3e45ec` |
| `request_add_soldier` | `0x59210 → 0x59b60` | `0x3dfba7 → 0x3dfbbf` | `0x3e4578 → 0x3e4594` |
| `request_remove_soldier` | `0x5b140 → 0x5bad0` | `0x3dfe0e → 0x3dfe26` | `0x3e476c → 0x3e4788` |

〔观测〕Windows 遍历八个状态，增减各试玩家号 0、35、`u32::MAX`，56 次请求中 7 次到达目标。核对栈、管理器及转交的玩家号后停止。进入 `setup_and_start_game` 仍需检查两队和待移除表。全员 `-skip` 另走 Linux `0x473df8` 的状态 2 检查，`0x473e22` 直接跳到 `0x474490`。新玩家和电脑各两次初始配兵也检查 Setup，Linux 另四处调用为 `0x3df421`、`0x3df864`、`0x3e1362`、`0x3e1425`。〔推断〕这四处复用同一请求方法，内联后的 ELF 无法恢复原调用语句。

〔逐位〕[模式请求记录](../fixtures/mode_requests_truth.jsonl)包含 14 个合法初值各自对应的八个状态。每份映像执行 112 次。Linux 使用原版注册表、查找、读写、事件队列和序列化。Android、Windows、四版 Mac 的八个切片在模块查找和入队处使用替身，对照写入值、事件编号和模式字节。Mac 采用 pthread 互斥量替身，arm64 选择支持 `ldapur` 的 CPU 模型。未测试锁竞争。

| 档位 | Linux | Android | Windows RVA | Setup 下按原枚举序号列出新值 | 事件 |
|---|---|---|---|---|---|
| 坐标轴 | `0x4764b0` | `0x4ac6ec` | `0x5b750` | 3、0、1、2 | 45 |
| 函数 | `0x477410` | `0x4ad698` | `0x5c520` | 1、0 | 46 |
| 回合 | `0x476730` | `0x4ac9e8` | `0x5b9d0` | 1、0 | 47 |
| 计时 | `0x4765f0` | `0x4ac868` | `0x5b890` | 1、2、3、4、5、0 | 48 |

〔观测〕其余七种状态均在查找目标管理器前返回。Linux `0x476776` 调回合模式 getter 时为共享借用，`0x47679b` 调 setter 时为独占借用。发 47 时仍持有回合锁。其他三项写在模式管理器内，四个请求都只发一条对应的事件。

```bash
PY=.reference/venv/bin/python
$PY re/tools/game_state_platforms.py --history --check
$PY re/tools/mode_requests.py --check
$PY re/tools/mode_publish.py --check
$PY re/tools/client_remote_dispatch_oracle.py --check
$PY re/tools/state_callbacks_oracle.py --check
$PY re/tools/backend_requests.py --check
cargo test --offline --test state_callbacks_truth --test client_remote_dispatch_truth --test gsm_c2s_e2e_truth
```

## 125. 静音按钮、图标与总线

〔观测〕Linux 根节点在 `0x3a439c` 调用 `GraphwarAudioControl::new`，把返回的 Rc 存到 `+0x16f0`。`0x3a440b` 读玩家配置 Rc 的 `+0xc5`，`0x3a4413` 调 `set_muted`。先以 `0x9bac98` 的两处引用验证 GOT 扫描，`get_bus_index` 与 `set_bus_mute` 的调用和图标更新顺序另由原版机器码执行核对。旧的 `SoundHandler` 标签归属见 [资源记录](17-resources.md) §3。

〔观测〕[按钮探针](../tools/audio_mute.py)在 Linux 构造器的实际返回对象上执行 `process_button_pressed("toggle_mute")`。组合控制器有无、用户位、隐式位、保存位共 16 路。`0x3b174f` 取不到控制器就返回。其余各路 `0x3b1782` 读音频 Rc 的 `+0xe8`，翻转后在 `0x3b179b` 调 `0x4c11d0`。先更新图标和 Master，再释放音频对象的可变借用，写玩家配置，在 `0x3b17c9` 调保存，返回后递增修改计数。保存钩子观测到旧计数和新用户位。两个偏好位冲突时以控制器为准，隐式位保持不变。另两次空纹理表调用仍更新总线。探针替代 Godot 和档案保存，写盘见下方场景对照。

〔逐位〕Windows COFF 的 `GraphwarAudioControl::update_muted`（RVA `0xce7d0`）以两个标志为输入。四种组合均查找 `Master` 并把两者的或值传给同一索引。`set_muted`（`0xd0e10`）与 `set_hidden_muted`（`0xce940`）在索引为 17 时共 16 路，逐项核对两个字节与引擎调用次序，包括设为原值的情况。Linux 的 [55 步记录](../fixtures/audio_control_truth.jsonl)中 `master` 有 10 次总线写入和 5 次图标赋值。两平台都用原版散列与查表指令读取合成纹理。图标回调期间纹理加载器处于共享借用，查总线时已释放。〔推断〕两条设置路径内联了同一操作。〔未知〕独立入口在 Rust 源码里是否通过 `self` 取标志，无法从优化后的两个寄存器还原。

〔逐位〕[双端场景](../tools/profile_scene.py)在 Godot 4.7.2 隔离回环内分别比较原版与开发版、原版与玩家版。每轮 6 组配置，各取启动、进入玩家页、首次切换、改名、再次切换五个样本，核对静音读数、图标名主体、图像尺寸、格式、解码字节 SHA-256 和档案内容。两种图标均为 128×128。原版资源路径为 `.svg`，复原端直接加载 `.ctex`，保留这一差异。卸载后再核档案。该对照不测扬声器输出。

```bash
PY=.reference/venv/bin/python
$PY re/tools/audio_mute.py
$PY re/tools/audio_control_oracle.py --check
$PY re/tools/player_config_oracle.py --check
cargo test --offline --test graphwar_audio_control --test player_config_truth
# 预先部署开发版并构建玩家版
unshare --user --map-root-user --net bash -ec '
    ip link set lo up
    python3 re/tools/profile_scene.py --check
    python3 re/tools/profile_scene.py --check --client .gw2-build/client
'
```

### 125.1 回放退出时的音效资源

〔观测〕在回环隔离环境中，旧版 [回放对照](../tools/replay_scene.py) 把场景释放后的等待固定为五帧。原版 `1782640520` 偶有 `DONE` 后报告两个对象、一个资源仍被引用，进程状态为 0。固定 120 FPS 并开详细日志，原版与玩家版各 18 次未重现。在原版上将等待缩到一帧，轮换帧率上限 60、120、180、240 各四次，16 次中 6 次报错。详细日志均指向 `AudioStreamMP3`、`AudioStreamPlaybackMP3` 和 `res://sounds/pop.mp3`。〔推断〕退出时播放实例尚未完成释放。首次未带详细日志，不能确认当时的对象名，也未证明正常游戏中存在持续泄漏。

〔观测〕保留 15 个界面样本和错误检查。最后一次退出后，先确认五个音效流在缓存中，再释放场景，逐帧等到这五个资源都离开缓存。逾 1.5 秒仍未释放即失败。原版与开发版三份回放各 15 处相同。附加的 16 次运行按上述帧率轮换，两端均释放五个流并正常退出。附加轮只检查各自的界面约束和资源释放。玩家版另跑三份回放，逐项核对 45 处界面读数。

```bash
unshare --user --map-root-user --net bash -ec '
    ip link set lo up
    python3 re/tools/replay_scene.py --check --check-teardown
    python3 re/tools/replay_scene.py --check --client .gw2-build/client
'
```

## 126. 申请玩家、换队与移除

〔观测〕Linux 2.0.60 的 `0x4739c0`、`0x473e50`、`0x475590` 都在查第一个模块之前判断是否处于 Setup。`re/tools/roster_requests.py` 用原版客户端构造器装配管理器，设服务端身份，记录管理器查找、借用、`0x3d3530` 入队与 `0x504500` 序列化的结果。16 组共 73 步、128 条即时事件。每次移除都停在订阅者执行之前，避免把后续级联算作请求本身的写入。

- 申请玩家只查阶段与人数上限。锁定房间时直接调用仍能连加十人，第十一次不取号。是否接纳新连接另有判断。成功依次发玩家、队伍、颜色。`eax` 区分成功和失败，`edx` 在成功时给出 ID，`0xffffffff` 和 0 都可返回。
- 换队先以可变借用读队伍，查不到就返回。命中后发玩家的 24、61，再持有士兵表共享借用，按桶序给其名下每个士兵发 24。两名玩家的士兵交错加入也不串队。两队各一名玩家时，第一队多出的两名士兵会让下一名玩家加入第二队。
- 移除用玩家的连接号和全表最小无符号连接号比较。查得到且不同才先发 72。同一连接的其他玩家也受这条规则约束。Setup 内即使查无此人或归房主，仍把请求的 ID 追加到待移除表并发 14。

〔逐位〕`re/tools/roster_platforms.py` 在 Linux、Windows、Android 2.0.60 与 macOS 2.0.53、54、57、60 每版双架构上执行这三个入口。每份映像各比 68 次调用、113 条即时事件的有效字段、入房返回值、ID 游标和待移除列表，同时检查取模块顺序和随机流位置。跨平台探针提供模块引用、初始表、系统设施和固定种子，五次加兵的 15 条事件只在 Linux 完整注册表中执行，跨平台比较借其结果设置前置条件。各端先对自身桶序，跨进程只按士兵 ID 比后缀。最后一组十名玩家陆续转入同一队，六色用满后四次走随机 RGB，共消耗 42 个 32 位字。未覆盖自然随机种子、网络接入或不同系统的实际调度。

`fixtures/roster_requests_truth.jsonl` 保存 Linux 步骤。复原端通过房间的共享编号、队伍、颜色和事件队列执行，测试才指定初始编号和随机流。

```bash
PY=.reference/venv/bin/python
$PY re/tools/roster_requests.py --check
$PY re/tools/roster_platforms.py
$PY re/tools/id_maker_oracle.py --check
cargo test --offline --test state_callbacks_truth --test id_maker_truth --test gsm_c2s_e2e_truth
```

## 127. 士兵与靶子从创建到开局

〔观测〕Linux 2.0.60 的 `re/tools/entity_setup.py` 使用原版管理器和共享事件队列，在客户端注册表上设服务端标志。测试预置指定外观与队伍，不登记玩家，直接执行下列五个入口。记录取模块顺序、嵌套调用、取号、队列即时写入和待移除表。18 组中共 94 步，得到 280 条事件。

| 入口 | Linux | Windows RVA | Android | 原版行为 |
|---|---|---|---|---|
| `add_soldier_to_player` | `0x474a10` | `0x59b60` | `0x4aaab4` | 先取士兵、队伍、外观、实体特效。已有五名就返回，不再借用后三个管理器，不取号 |
| `remove_soldier_from_player` | `0x476830` | `0x5bad0` | `0x4acb34` | 收集名下士兵，释放借用后只把末项排入待移除表并发 14。没有士兵就跳过 |
| `set_player_num_soldiers` | `0x476320` | `0x5b5f0` | `0x4ac520` | 只在 Setup 读一次原人数，按差值反复调前两项。每次调用重新取士兵管理器 |
| `add_target` | `0x46f310` | `0x54a70` | `0x4a5704` | 取靶子、外观、实体特效。发 23 后才查队伍模块，按传入的队伍发 24，再发 51、56 |
| `set_all_alive` | `0x470b70` | `0x561b0` | `0x4a6de4` | 先取生命管理器，逐个处理士兵，再取靶子表。每个实体单独借用生命管理器并发 27 |

〔观测〕加兵直接调用可以跨阶段，入口外的准备页检查另见 §124。士兵有队伍才发 24。皮肤、脸、帽子独立继承，缺项跳过，空字符串仍继承。皮肤开头四字节为 `bot_` 时登记灰烬，否则登记通常的死亡特效。原版 `0x474bd1` 与 `0x474bff` 分开借用队伍管理器。外观回写逐项释放读借用，`0x441e30` 写特效表前已将 56 入队。靶子和士兵都等到统一登记存活时才发 27。

〔逐位〕`re/tools/entity_setup_platforms.py` 在 Linux、Windows、Android 2.0.60 和 macOS 四版双架构上分别复跑 94 步，比较事件有效字段、ID、查表顺序、加减次数、表中写入的字段及待移除项。模块查找返回、系统设施和初始表由探针提供。士兵和靶子的遍历顺序先在各端按自己的表核对，跨端再比登记的实体集合。复原端在同一组输入上读实际队列。哈希种子不同，跨进程不要求末项是同一个数值。

〔观测〕从空表设到 7 名的那次，七次尝试中只有前五次创建。由 5 设为 2 时，队列处理前同一名士兵连续被选三次。另用 `state_callbacks_oracle.py` 跑完订阅者，`bot_3` 组实际还剩四名。这个实验没有测量用户分次点击的间隔。

```bash
PY=.reference/venv/bin/python
$PY re/tools/entity_setup.py --check
$PY re/tools/entity_setup_platforms.py
$PY re/tools/state_callbacks_oracle.py --check
cargo test --offline --test state_callbacks_truth --test id_maker_truth --test gsm_c2s_e2e_truth --test turn_manager_truth
```

## 128. 开局条件、房间属性与首回合

### 128.1 双队和待移除记录

〔观测〕`re/tools/start_conditions.py` 在每份映像上分别交叉 12 组士兵与靶子、8 个阶段、2 种待移除状态。队伍表另有两个不在士兵或靶子表内的玩家 ID，分别属于两队。原版查队伍、士兵、靶子三个模块，先遍历士兵，再遍历靶子。每个实体都读一次队伍，已经看齐两队也不会提前退出。查不到的键不贡献队伍。两队都出现且待移除表空才生成地形，随后开局。各端均在 192 组中放行相同的 48 组。这个入口可由投票换图调用。准备页外层 `request_start_game` 另有阶段判断，见 §124。

| 映像 | `setup_and_start_game` | 本次截断的地形调用 | `start_game` |
|---|---|---|---|
| Linux | `0x474490` | `0x474856` 调 `0x466d20`，两组回调来自默认生成路径 | `0x46f690` |
| Windows RVA | `0x59730` | `0x59a22` 调 `generate_level`（`0xd6b90`） | `0x54d90` |
| Android | `0x4aa614` | `0x4aa914` 调 `generate_level`（`0x3db780`） | `0x4a5b38` |
| Mac 2.0.53、54 双架构 | 同名入口 | `generate_level` | 同名入口 |
| Mac 2.0.57、60 双架构 | 同名入口 | `generate_level_custom` | 同名入口 |

〔观测〕比较范围为实际查表、各自的桶序、借用与释放、是否调用两项及其顺序。模块查找提供受控引用，在地形和开局入口记录参数并返回。此组不运行地图生成或联网。完整开局另用 §23.1 的投票路径和下述原版执行验证。

### 128.2 设置属性

〔逐位〕实跑具名或已定位的独立入口，对照存储和入队的有效字段。每次调用都发一条，即使新值与旧值相同。`None` 与 `Some(0)` 的标志字不同，空选项忽略第二个字。房间名的输入缓冲区移入状态，非空事件另持一份内容相同的字符串。样本包括多字节文本、内嵌空字符、空串和 257 字节名称。外层请求的截断规则另计。

| 方法 | Linux | Windows RVA | Android | 每份调用 | 有独立入口的映像数 |
|---|---|---|---|---:|---:|
| `set_turn_limit` | `0x472400` | `0x57970` | `0x4a84dc` | 6 | 11 |
| `set_turn_count` | 开局处内联 | `0x57900` | `0x4a8460` | 6 | 6 |
| `set_lock` | `0x477fa0` | `0x5d080` | `0x4ae258` | 5 | 7 |
| `set_name` | `0x478010` | `0x5d0f0` | `0x4ae2d4` | 7 | 11 |

Mac 2.0.57、60 没有单独的 `set_turn_count` 和 `set_lock` 同名路径，未将其计入这两行。`fixtures/start_conditions_truth.jsonl` 保存决策和四组写值。独立回合计数序列采自 Android，另外三组采自 Linux。

### 128.3 首回合借用与顺序

〔观测〕Linux `re/tools/turn_manager_oracle.py` 在 `0x46f690` 入口前预置投票、胜者与非零回合数。14 组执行 17 次开局，共清空 92 个士兵函数，洗牌与旋转消耗 101 个 32 位字。`0x470b70` 入口前已清空投票并重置胜者。`0x455e30` 每次在士兵共享借用和函数管理器独占借用下接收空串与空选项。`0x46f914`、`0x46f985` 发布回合数 0 和游戏名。`0x463da0` 推进回合时仍持有回合管理器的可变借用，`0x4780c0` 进入等待函数阶段前已释放。此组用给定的随机字和玩家表，未测自然随机种子。

```bash
PY=.reference/venv/bin/python
$PY re/tools/start_conditions.py --check
$PY re/tools/turn_manager_oracle.py --check
$PY re/tools/turn_initialization_oracle.py --check
$PY re/tools/state_callbacks_oracle.py --check
cargo test --offline --lib setup_and_start_game
cargo test --offline --test state_callbacks_truth --test turn_manager_truth --test level_generation_flow_truth
```

## 129. 出生点、爆炸粒子与战役轨迹

### 129.1 同一轮布点的两种三角函数环境

〔观测〕`re/tools/sincos_oracle.py` 在 PE `0xd63d0` 运行完整的 `GraphwarLevelGenerator::place_entity`。布置空表和队列，提供三种模块查询和指定的随机字。`0x67810` 将字转换为均匀数，距离检查、网格、重试、`set_position` 及入队都执行原指令。PE `0xd67e1` 调用 `0x13753d0`，`0x13753e0` 同时计算正弦和余弦。Linux `0x465e28` 使用 glibc。只在 0 至 2π 的实际角度范围复用 PE 的 `fsincos` 路径。

〔逐位〕`level_generator_truth.jsonl` 的 19 组输入共尝试 321 次，调用 `is_obstacle` 892 次。用宿主 glibc 计算 PE 的正余弦时，所有查询坐标、位置消息载荷与返回值均符合 Linux 记录。改为 Wine 同进程的原版 Windows DLL 后，14 轮的第 24、25、26 号探针（从零起算）各有一个纵坐标不同，共 42 个，均为角度 π。每次重试的查询次数和先后次序、最终 `PosInfo` 与返回值不变。`windows_placement_deltas.jsonl` 逐项保留改动前后的位型。〔未知〕其他障碍布局下是否会跨过网格量化边界。

### 129.2 爆炸的 80 个粒子

〔观测〕Linux `0x3cb184 → 0x4ea690` 对应 PE `0xc7400` 的 `EffectData::new`。Linux 爆炸分支从 `0x4ea6cb` 初始化向量，`0x4ea729..0x4ea75b` 以索引乘 48 写入位置、速度、时间和相位。`0x4eb471..0x4eb475` 用相同步长求更新范围。前 64 个多边形的速度上限为 7.5，后 16 个小圆的上限为 3.0，时间字段为输入 tick 加 10 和持续 15 tick。旧名 `PatternSegment` 及关卡模块中的重复实现已移除。`struct_audit2.tsv` 保留历史检索键，`struct_audit4.tsv` 第 ⑦ 项复核指令。已读字段截止到 `+0x28`，尾部 7 字节和原始字段名仍未知。

〔逐位〕两条 xorshift 流加一条混合流，各取 160 个 64 位字。混合流先取 `levelgen_draws.txt` 的 120 字，再补 40 个边界输入。前 120 字来自地形随机流，此处仅复用输入。每个平台单独核对 240 个粒子的已知字段，`linux_explosion_streams.jsonl` 和 `windows_explosion_streams.jsonl` 保存逐粒子的速度位型。固定 glibc 的对照组全部一致。用原版 DLL 的 `sincos` 后，混合流的 16 个粒子各有一个速度分量与 Linux 不同。〔未知〕自然运行中产生这些输入的随机状态与调度。

### 129.3 战役与数学内核

〔逐位〕`re/tools/windows_campaign_paths.py` 取 Linux 战役的修正后表达式、起点、模式和障碍裁剪下标，直接调用 PE `MathFunction::new`（`0x2ead0`）和 `calculate_function`（`0x11d000`）。核对末点横坐标、点数及每个障碍命中点的双精度位型。15 组流程共 40 条保留路径，166,253 个点。〔观测〕小端坐标序列的 FNV-1a 64 位摘要有 10 条与 Linux 不同，包括第 2 关第 174 tick 的 5,462 点。测试按平台选用摘要，保留 409 步的事件、结算、网格和生命检查。摘要相同的路径未逐字节存档。这次没有在 Windows 原版中重跑整台战役服务器。

〔逐位〕在本机 Wine、x87 `0x027f` 下，直接调用 Windows DLL 的七个数学入口，复原端对 30,106 个输入逐位一致。历史真机严格对照仍失败，`ln` 1、`log10` 66、`tan` 72 条与本机不同。原版 DLL 与历史记录有相同的差异。原始 TSV 保留不变，见 [C-12](CONFLICTS.md)。同进程开关只用于测试。§41 的算子派发还另测 `0x037f`。 Windows 11 复跑见 [验证 §137](06-verification.md#137-windows-11-与-wine-的同机数值对照)。

在 Linux 上运行以下检查。

```bash
PY=.reference/venv/bin/python
$PY re/tools/sincos_oracle.py --check
$PY re/tools/struct_audit.py tsv2 --check
$PY re/tools/struct_audit.py tsv4 --check
cargo test --offline --test effect_drawer --test campaign_cycle_truth
cargo test --offline --lib graphwar_level_generator::
```

Windows x64 Python 安装 Unicorn，按[构建说明](18-build.md)准备原版 DLL、运行库与 `.reference/windows/graphwarrust-2.0.60.dll`。以下使用 PowerShell，`$dll` 指向有运行库的原版 DLL。默认的历史严格检查与同进程对照分开运行。

```powershell
python -I re/tools/sincos_oracle.py --original $dll --check
python -I re/tools/windows_campaign_paths.py --original $dll --check
cargo test --offline --release --features player-build --test campaign_cycle_truth --test effect_drawer
cargo test --offline --release --features player-build --lib graphwar_level_generator::
cargo test --offline --release --features player-build --lib matches_the_direct_original_windows_math_oracle
$env:GW2_WINDOWS_MATH_ORACLE = 'dll'
try {
    cargo test --offline --release --features player-build --lib matches_the_direct_original_windows_math_oracle -- --nocapture
} finally {
    Remove-Item Env:GW2_WINDOWS_MATH_ORACLE
}
```

## 130. 房间命令与快照读取

〔观测〕Windows 2.0.60 的 `GraphwarGameServer::new` 在 `0x16ffcb..0x16ffdb` 把 `+0x30` 初始化为空串。`set_name` 在 `0x170b3d..0x170b61` 复制传入的 UTF-8 并替换这份字符串，随后才检查发送端。`0x170b8d/0x170b91` 拼接 `name_`，`0x170bdc` 发往命令队列。`reset_modes` 在 `0x16f6b6..0x16f6ee` 发送同名的 11 字节命令。`setup_level`（`0x16f730`、Linux `0x44f1f0`、Android `0x48297c`）原样发送关卡键。复原端返回的投递成功值仅供宿主诊断。

〔逐位〕`re/tools/server_room_oracle.py` 执行原 DLL 的构造、`start` 分配通道部分（`0x170310..0x17063a`）和收发函数，在启动线程前停下。七次改名覆盖空串、中文、内嵌零字节和已有前缀，再发重置与关卡键。没有发送端时零次投递，连接时重复八轮共读回 72 条消息，销毁接收端后仍尝试发送九条。对照 `fixtures/server_room_truth.jsonl` 的投递命令和最后请求名。〔观测〕三个阶段中仅入队都没有改动服务端共享快照或更新标志。工作线程的命令消费另见 §51。

〔观测〕Windows `is_game_info_updated`（`0x16fd90`）只检查 `+0x50` 指向的更新标志。`get_game_info`（`0x16f7f0`）先锁该标志，`0x16f846..0x16f84b` 在第三个寄存器参数为零时清除标志，随后锁 `+0x48` 指向的房间信息并独立复制非空房名。`0x16f8f6/0x16f918` 先放标志锁再放信息锁。Linux 工作者两次回调均在 `0x44eb52/0x44eba6` 按相同顺序取锁，`0x44eb8e` 置位，写完信息后才在 `0x44ece9/0x44ed0d` 依次放信息锁和标志锁。复原端据此修正了写者提前释放标志、读者可能消费到旧快照的时序。

〔逐位〕构造默认值及两份经 PE `0x1a78c0` 解码的 IPv6、IPv4 房间，交叉初始标志与是否保留标志共 12 例。逐例比对 `0x1aaea0` 序列化的九字段 JSON 和读取前后标志。〔观测〕`RoomServerRoomProvider::process` 在 `0xe8763/0xe8b1e/0xe8db3` 读取时保留标志，`0xe8e71` 查询更新后在 `0xe8e88` 清除。该路径与 Linux `0x515e22` 从客户端获取 LAN 广播内容的路径分开。〔未知〕这些离线样本无法判定公网目录服务的部署或互通情况。

〔观测〕`GraphwarServerConnectionHandler::get_client_id`（Windows `0x19f6b0`）在 `0x19f6ec` 取首个有效控制位，`0x19f6fb` 按 48 字节桶取键。六组布局含空表、零、最大 u32、跨 16 桶和键值逆序。关卡命令的内联路径见 Windows `0x172631..0x17266a` 和 Linux `0x4523a5..0x4523fc`（40 字节桶）。选中的连接还须已有玩家（Linux `0x499afe`）。两侧表的迭代顺序取决于各自桶布局。

〔观测〕Windows x64 的 `GraphwarLanBroadcasterV6::new` 在 `0x190d31/0x190d44/0x190d4b` 写 `+0xa8` 的 SOCKET、`+0xb0` 的组播地址和 `+0xc0` 的端口。`0x12eeb7..0x12eec9` 将 200 字节复制到后端 `+0x110`。`0x12fed7..0x12ff3d` 的玩家配置、订阅、客户端和 Broker 槽分别位于 `+0x1d8/+0x1e0/+0x1e8/+0x230`。ELF 广播器占 192 字节。〔逐位〕对零、37 和超过 32 位的三个模拟句柄分别执行两次 `stop`（`0x190e20`），每组仅调一次替代的 `closesocket`，即使失败也把句柄改成全一，缓冲区其余字节不变。后端停止整个广播槽另见 Linux `0x514d20`、Android `0x407068`。

```bash
.reference/venv/bin/python re/tools/server_room_oracle.py --check
.reference/venv/bin/python re/tools/server_lifetime_oracle.py --check
.reference/venv/bin/python re/tools/backend_lan_oracle.py --check
cargo test --offline --test server_connection_truth --test server_lifetime_truth --test backend_lan_truth
cargo test --offline --lib -- graphwar_backend:: graphwar_game_server:: graphwar_lan_broadcaster_v6::
```

## 131. 目录浏览连接与系统统计

〔观测〕2.0.60 Windows x64 COFF 中，`ServerBrokerRequestConnectionClient::new`（`0x1ab0c0`）接收已连接的流和地址，设置非阻塞再读时钟。地址、流、连接时间分别位于 `+0/+32/+40`。Linux 和 Android 的内联路径将时间放在开头，见 §49。浏览连接的客户端、服务端在 `0x1ab0b0` 共享 `send_event`，提供端客户端 `0x19e840` 也跳到 `0xe7c40`。两种客户端构造分别写 56 和 40 字节范围内的字段。

〔逐位〕`re/tools/windows_broker_oracle.py` 执行用户提供的 DLL。替代套接字原语、时间、哈希种子、分配与标准输出，保留原版两层读写循环、事件编解码和表操作。四组写入对照版本、房间、短写和写失败的实际字节与错误。十组读取各执行一次客户端 `process`（`0x1ab170`）和服务端 `read_event`（`0x1ab4c0`），比对序列化的事件和剩余字节数。〔观测〕客户端一直读到空帧、半帧或 WouldBlock，遇硬错误整批作废。服务端只读一次，`0x1ab4fb` 将 WouldBlock 折成空帧。〔推断〕服务端的返回值在复原代码中写成两层 `Option`，区分断开、保留和有事件。

〔观测〕`ServerBrokerRoomRequestHandler::new`（`0x1abf30`）绑定 IPv6 未指定地址，绑定失败原样返回错误，成功时初始化非阻塞监听器、连接表、版本表和请求端口（`+0/+8/+56/+104`）。`accept_connections` 在 `0x1ab6dc` 循环接收，`0x1ab7b8` 对 `GraphwarIdMaker` 的 `CURRENT_ID` 取号，遇 WouldBlock 返回本轮新 ID。`process`（`0x1ac120 → 0xf95d0`）对每条连接只读一次。`0xf988c..0xf98b1` 只在收到 `VersionInfo` 时更新记录。`get_clients_systems` 在 `0x1aba83..0x1abb9b` 按系统字符串统计 32 位计数。

〔逐位〕`fixtures/windows_broker_requests.jsonl` 另含 16 步连续操作，共接收八个模拟浏览者。对照新 ID 顺序、连接与版本、系统计数、每条流的残余输入和输出字节。〔观测〕首次广播时五人均未上报版本，仍都收到房间。重复上报覆盖原值，系统名可以为空。单发 `0x1abc80` 对未知 ID 不操作。广播 `0x1ab650 → 0xf9080` 的两条连接分别于前缀与正文失败，其余三人均收到完整消息。失败和断线都会清除对应版本。推进脚本时钟 600 秒的一步没有使连接过期。〔未知〕这里没有验证公网部署、外部调度的超时策略或线上房主行为。

```bash
.reference/venv/bin/python re/tools/windows_broker_oracle.py --check
.reference/venv/bin/python re/tools/broker_events_oracle.py --check
.reference/venv/bin/python re/tools/broker_lifetime_oracle.py --check
cargo test --offline --test windows_broker_truth --test server_broker_request_connection
unshare --user --map-root-user --net bash -ec 'ip link set lo up && python3 re/tools/broker_scene.py --check'
```

## 132. 目录中的房间提供端

〔观测〕2.0.60 Windows DLL 有独立的 `ServerBrokerRoomProviderHandler`。`new`（`0x1ac640`）和 `accept_connections`（`0x1ac130`）把监听器、连接表、请求端口装在 `+0/+8/+56`。`0x1ac2a7` 与 §131 共用进程内的 `GraphwarIdMaker`。提供端客户端 `0x19e850` 初始化地址和流，`0x19e840` 发送。目录侧 `0x19e8f0` 构造每条连接，`+0/+16/+48/+56/+104` 依次为心跳时间、来源地址、流、独立房间表和从 `::1` 解析的 IP。

〔观测〕`0x19e920..0x19e99d` 将来源地址中的 IPv4 映射 IPv6（如 `::ffff:192.0.2.1`）规范化为 IPv4，保留端口。普通 IPv6、`::192.0.2.33` 和直接 IPv4 均保持原地址族。`0x19eb20` 连读事件，对房间信息和移除消息中的 `::1` 换用来源 IP。样本中的 `127.0.0.1`、`::ffff:127.0.0.1`、`::` 和其他 IPv4 未替换。`0x19f170..0x19f18f` 克隆事件写表，`0x19ef74` 按地址删除。重复更新、删除不存在的地址仍产生下行事件。`get_full_info_events`（`0x1ac490`）在两层表内取引用，逐一核到返回的指针等于内层 104 字节桶的 `+32`。

〔逐位〕`0x19ed60` 收到心跳才读时钟并重置。`0x19f299/0x19f2cf` 分别处理 WouldBlock 和空帧，原 DLL 在 60 秒整仍返回有效向量，在 60 秒加 1 纳秒返回空值。心跳若已能读到，先处理它再判超时。硬读错和超时丢弃本批增量，已经写入或移出的房间仍影响后续清理。〔观测〕`process`（`0x1ac790 → 0xf8a90`）为断开连接上每个仍存的地址返回移除事件。两个连接上报同一地址时，完整列表保留两条记录。任一连接断开时它会发出一次移除，另一连接的记录继续保留。线上是否存在这样的重复登记仍为〔未知〕。

〔逐位〕`re/tools/windows_providers_oracle.py` 用 §131 的 TCP 边界、原 DLL 事件读写和纳秒时钟，生成 `fixtures/windows_broker_providers.jsonl`。16 步、八个连接，对照连接 ID 和来源、最后心跳时间、房间所属、序列化的完整事件及增量、未消费字节数。哈希表种子不同，跨桶按多重集比较。单一提供端三条房间消息的顺序另经 Rust 端贯通检查，浏览列表大小依次为 1、2、1，断开后为零。该贯通检查只作回归保护。

```bash
.reference/venv/bin/python re/tools/windows_broker_oracle.py --check
.reference/venv/bin/python re/tools/windows_providers_oracle.py --check
cargo test --offline --test windows_broker_truth
```

## 133. 提供端的房间数量和心跳

〔观测〕Windows 2.0.60 的 `RoomServerRoomProvider::new`（RVA `0xe8250`）调用 `TcpStream::connect_timeout`，失败直接返回错误。成功后 `0xe84df` 构造 §132 的发送连接。x64 对象为 136 字节。房间向量、基名、上次心跳时间和连接在 `+0/+24/+48/+64`。可选首端口、总房间上限、目标空房数和可选通告 IP 在 `+104/+108/+112/+116`。〔推断〕原版字段名、参数的源码类型及调用者传入的配置未恢复。

〔观测〕`process`（`0xe8700`）在 `0xe8763` 用 §130 的保留标志读法统计人数为零的房间。缺空房时不超过总数上限，按当前长度加一为房间编号。`0xe87f2/0xe87fa/0xe8937` 依次构造、启动、命名。基名为空仍在编号前留一个空格，可选首端口从 65535 起依次得到 65535、0、1、2。空房过多时只看末房，遇到有人即停止。`0xe8c90` 成功写出 `GameRemoved` 后 `0xe8cac` 才停止并移出该房间。

〔观测〕`0xe8db3..0xe8e27` 先遍历所有剩余房间。无人且名称、坐标轴、函数、轮次、时限或锁定状态偏离默认值时发送 `reset_modes`。只把状态改成 `EndingGame` 不触发重置。`0xe8e71..0xe910f` 再依次通告有更新的房间。`get_game_info(false)` 在发送前消费当前标志。配置通告 IP 时，房间信息和移除事件均替换 IP、保留端口，日志也显示替换后的地址。

〔逐位〕`re/tools/room_provider_oracle.py` 让原版执行构造、快照读取、命令、序列化和错误分支，替换建连、TCP 读写、读钟与工作线程启动。`fixtures/room_provider_truth.jsonl` 共 40 行。对照每次写出的全部字节、各房间命令、更新标志、返回错误与最后心跳的纳秒值。以下行号从 1 起。

- 第 3–6 行，恰好 10 秒不发，超过 1 纳秒即发。`0xe911b..0xe9167` 在写入前再次读钟。第二次读钟另推 37 纳秒，即使写失败也记下新时间，下一轮不补发。
- 第 25 行，首房写出两字节前缀和三字节正文后失败。第二间已收到重置命令，首间标志清除、第二间标志保留，本轮没有检查心跳。
- 第 39–40 行，第三间移除成功，第二间在前缀写完后失败。只停止第三间，剩余两间仍有更新。下一轮移除第二间，重置并通告第一间，再发送心跳。

〔未知〕样本没有执行房间工作线程，也没有访问线上目录。未确定实际部署版本、调度频率或运营方的房间配置。普通客户端不会自动启动此提供端。

```bash
.reference/venv/bin/python re/tools/room_provider_oracle.py --check
.reference/venv/bin/python re/tools/windows_providers_oracle.py --check
cargo test --offline --test windows_broker_truth
```

## 134. 目录服务的状态页

〔观测〕Windows 2.0.60 的 `ServerBrokerHttpHandler::new`（RVA `0xe9360`）以 `0.0.0.0:` 和传入的 `u16` 拼出地址，`0xe947e` 调用 `tiny_http`。成功分支移入 48 字节，失败在 `0xe9521` 走 `src/server_broker_http_handler.rs:12:79` 的 `unwrap`。夹具里的 42972 是测试输入，线上地址和端口未知。复原端仅在显式调用此构造函数时启动，普通玩家启动路径没有新增监听。

〔观测〕`process`（`0xe95b0`）在第一次 `try_recv` 之前读取两个连接表的长度（`0xe95d7`、`0xe95eb`）。`0xe96b3..0xe96d7` 比较整个 URL。恰为 `/graphwar_status` 时，每份应答在 `0xe980e` 调用[浏览者系统统计](#131-目录浏览连接与系统统计)，`0xe99c1` 逐行追加。其他 URL 包括附加查询串、斜杠和大小写变化，在 `0xe974d` 返回空正文的 400。应答写失败后继续取请求，读失败或暂时无请求则结束本轮。

〔逐位〕`re/tools/windows_status_oracle.py` 在本地 PE 中执行连接表更新、版本解析、请求循环、路由和应答构造。替换 TCP 和 HTTP 收发、监听与系统服务，不访问线上目录。`fixtures/windows_broker_status.jsonl` 十行涵盖构造、收发错误和统计。第 6 行有 2 个提供端和 5 个浏览连接，未上报版本时只有两行总数。第 9 行读错后留下的请求到第 10 行才处理，读到新总数 3 和 6。复原端以回环 HTTP 复查状态码、Content-Type 和正文，保留换行，只对前两行之后的系统分组排序。哈希遍历顺序和 HTTP 传输分块未作逐字节承诺。

```bash
.reference/venv/bin/python re/tools/windows_status_oracle.py --check
cargo test --offline --test windows_broker_truth --test logger_truth
```

## 135. 从指定节点查找后代

〔观测〕Windows 2.0.60 的 `GraphwarNodes::get_child_node_by_name`（RVA `0x1d0d10`）直接跳入 `get_node_by_name_rec`（`0x1cd280`）。`0x1cd4cc` 调用 `owned_cast`（`0x1688c0`），后者在 `0x168902` 读取 `GraphwarButton` 的 `CLASS_ID`（COFF `0x14b7000`）。它不先取场景根，也不匹配传入的节点本身。与 [Linux 的场景树查找](#10-函数历史事件派发与场景查找) 分开计数。

〔逐位〕`--windows` 先复算 Linux 夹具，再从 PE 的子节点入口执行跳转、递归、名字比较分支和类型转换。引擎接口、字符串格式化、内存比较、类型成员关系和已初始化的类编号由探针提供。在同一棵七节点树上，逐项比较访问顺序、类型尝试和返回节点。首个成功为 7，全部不匹配返回空，只有最后一个同级节点成功时返回 6。三组均与 Linux `0x3ad570` 对应字段相同。

〔推断〕按同族方法保留泛型签名。局域网与全局列表的加入按钮、房间玩家行的四个按钮使用该入口。原版 Windows 的 `0x3e10e`、`0x3e4c5`、`0x3f637`、`0x3f9f3` 和 `0xd52ed`、`0xd5473`、`0xd55f9`、`0xd577f` 直接调用递归体。原源码是否在这些调用点内联了外层入口仍未知。`--library` 核对 Linux 的 29 对独立方法和类型，并单列[根节点启动时的三次内联查找](#198-根节点启动时的窗口方向与控件绑定)。加 `--windows` 再核对子节点入口与 `GraphwarButton` 这一对。Linux 分母和 C-20 的历史分类保持不变。

```bash
.reference/venv/bin/python re/tools/graphwar_nodes_oracle.py --check --windows --library client/libgw2_rebuild.so
```

## 136. macOS 的事件记录、掩膜快照和字符截取

〔观测〕以下地址按 macOS 2.0.60 的 x86_64、arm64 顺序列出，均为各自切片内的虚拟地址。`re/tools/macos_method_check.py` 校验原库指纹，按符号选入口并在 Unicorn 中运行。系统内存与互斥锁调用由探针提供，未启动 macOS 或图形引擎。

| 入口 | x86_64 | arm64 | 检查对象 |
|---|---|---|---|
| `GraphwarGameRecorder::save_event` | `0x4c5f0` | `0xef710` | 派发时钟、事件复制、保存时机 |
| `GraphwarObstacleManager::get_image` | `0x1959e0` | `0x99428` | 返回独立字节向量，长度取自网格 |
| `GraphwarFunctionInput::substr` | `0x953b0` | `0xbd8a8` | 以字符为单位移动起点和截取 |

〔逐位〕从 `subscribe_to_events` 闭包 `0x4b250 / 0xecd10` 开始，经 `WeakCaller::call`（`0x6d3a0 / 0x2047c`）实际进入 `save_event`。复用 [Linux 录制夹具](../fixtures/game_recorder_truth.jsonl)第 40–52 行。替换取时钟模块和 `save_game`，核对 13 次事件的 tick、事件标记、有效字段、两段文本的独立拷贝、缓存长度和状态。三次进入保存的 tick 序列依次为 `[3,4,4,5]`、`[8,9]`、`[10,11,12]`。首次到达 `EndingGame` 时，记录向量和上次状态已经更新。重复的 `EndingGame` 只追加，紧跟的 `Setup` 会连自身一起清空。此处在保存入口停止，压缩、打开失败及落盘另见 [Linux 实验](#30-回放录制与读取)。

〔逐位〕在管理器 `+0x18` 提供共享网格，输入空、5 字节和 600,000 字节掩膜。两个切片均在返回前释放互斥锁。修改原网格首字节后，返回值仍与调用前的全部字节相同。〔观测〕`ObstacleDrawer::update` 首次构图路径 `0xb286c / 0xd1464` 调用此入口。更新矩形时另走锁内取数，x86_64 的加锁和解锁为 `0xb2638 / 0xb2785`。复原端首次取快照后才改写 Godot 字节数组。

〔逐位〕[字符夹具](../fixtures/input_substr.jsonl)的 15 个返回值在两种架构间逐字节相等。包括中文、组合符号、四字节字符、内嵌零、越界与长度为零。`substr("a12β😀xy", 2, 3)` 得 `2β😀`，长度为 0 会取到末尾。〔观测〕向右移动和删除在 `0x9383d / 0x94b0b` 调用前用 UTF-8 字节数检查剩余长度，截取本身按 Unicode 标量计数。四种光标操作实际传入 5、4、3、2，零长度只用于探针。

```bash
P=.reference/venv/bin/python
$P re/tools/macos_method_check.py --check
$P re/tools/game_recorder_oracle.py --check
$P re/tools/obstacle_manager_oracle.py --check
$P re/tools/obstacle_drawer_oracle.py --check
$P re/tools/obstacle_lifetime_oracle.py --check
$P re/tools/function_button_oracle.py --check
```

## 137. Windows 11 与 Wine 的同机数值对照

〔观测〕同一台 AMD Ryzen 9 7945HX，Windows 11 Pro 26H2 x64（KVM、host-passthrough、26300.10251）与 Wine 11.23。两侧直接执行 §41 指纹的原版 Windows 2.0.60 DLL。Windows 的 `msvcrt.dll` 为 `7.0.26100.10248`，SHA-256 为 `e045e776fe219818f50793ceb5024cb020f3e6a04c04d97a7712e4117025e9d9`。构建、原版载入与窗口核验见[构建记录](18-build.md#试玩构建与验收)。虚拟机使用微软系统运行库，未换物理处理器。

### 137.1 当前原版、复原端和历史记录

〔逐位〕在两个环境中分别设置 x87 控制字 `0x027f` 和 `0x037f`。每次复原端都与同进程原版吻合全部 30,106 个返回位型。Windows 11 上还逐项对了 §41 的算子分派、7,106 组构造输入、16,821 组回放输入及 224 条曲线的 13,511 个点。每种精度的解析、求值、坐标对照都没有差异。下面的差异只比较本次**原版**与[历史 Windows 数学表](../fixtures/windows_math_truth.tsv)。

| 运行环境 | 控制字 | sin | cos | tan | exp | ln | log10 | pow |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Windows 11 | `027f` | 0 | 0 | 0 | 0 | 1 | 0 | 0 |
| Wine | `027f` | 0 | 0 | 72 | 0 | 1 | 66 | 0 |
| Windows 11 | `037f` | 1,216 | 1,216 | 0 | 472 | 1 | 0 | 1,948 |
| Wine | `037f` | 1,216 | 1,216 | 72 | 472 | 1 | 66 | 1,948 |

〔逐位〕`tan`、`log10` 的跳板 RVA `0x1374bd0`、`0x1374b78` 分别读 `0x19c21b0`、`0x19c2128`。两个环境中，这两个槽的实际地址都等于各自系统 MSVCRT 的导出地址。直接调用与经跳板调用对 2,901 个 `tan` 和 4,949 个 `log10` 输入逐位相同。这 138 条跨环境差异可在系统库入口独立复现。另以 Windows 11 的 UCRT 代替七个数学入口作反例，两种精度分别相差 7,633、5,243 条。

〔逐位〕`ln` 的唯一历史差异在第 17,729 行，输入 `3ff1cb0395302059`。`0x1375890` 在 `0x13758ee` 调用 `__logl_internal`（`0x1378a80`），此例走 `FYL2XP1`，在 `0x13758f6` 存回双精度。两侧两种精度的 80 位中间结果都是 `3ffbd988ac7125d69c00`，恰在历史值 `3fbb31158e24bad3` 与相邻值 `3fbb31158e24bad4` 的中点。按最近偶数舍入得到后一值，差 1 ULP。独立的 110 位十进制对数结果位于从历史值向上 `0.499790093673808604` ULP 处。〔未知〕未见历史主机上的 80 位中间值，不能反推其处理器或控制设置。历史严格测试仍失败，保留原表与 [C-12](CONFLICTS.md)。

〔逐位〕Windows 11 上 `--check-fields` 对 70 次求值、104 次化简的有效字段与 224 条轨迹均通过。与历史 Windows 输出比，`027f` 三表相同，`037f` 的化简第 83 行（H14）、轨迹第 155 行（`exp`）不同，均从零编号。两种精度下，原版与适配器的完整化简缓冲区仍差 §120 的 J03、J08、K01 三条。〔观测〕§121 两种精度的原版搜索也重现了原有差分记录。§129 的 40 条战役轨迹共 166,253 个点，与对应的 PE 夹具相符。

### 137.2 直接比较两侧原版点列

〔逐位〕按 §120 对 1,291 条自然端点路径执行同一个测试 EXE。每轮先比较同进程原版和复原端，每轮均为 8,069,266 点、129,108,256 字节完全一致。另有 101 条控制端点单独检查。下表只比较自然端点的两份**原版**点列。横纵坐标按各自的 64 位位型计，四组均无点数差异。

| 左侧 | 右侧 | 变化的路径 | 变化的 x | 变化的 y | 各侧与 Linux 归档点数或 CRC 不同 |
|---|---|---:|---:|---:|---|
| Wine `027f` | Windows 11 `027f` | 60 | 0 | 52,705 | 548 / 551 |
| Wine `037f` | Windows 11 `037f` | 60 | 0 | 52,707 | 434 / 437 |
| Wine `027f` | Wine `037f` | 329 | 842 | 113,256 | 548 / 434 |
| Windows 11 `027f` | Windows 11 `037f` | 329 | 842 | 113,248 | 551 / 437 |

〔观测〕两组同精度的 60 条差异属于同样的 26 份回放，按夹具顺序把 `回放号:事件序号` 逐行用 LF 结尾，SHA-256 为 `32df1fcc4111d45b042fd662d0739de4034a5a3a447513dd71a105733d6c6c2d`。其中 43 条在两侧均与 Linux 不同，7 条仅 Wine 不同，10 条仅 Windows 11 不同。`corrected_function` 转小写后有 56 条含 `tan`、4 条含 `log`。这是文本分类，未逐次记录每个中间算子。点列投影的结果不能推广到整局结算或推断录像来自哪个系统。

### 137.3 复跑

在 Windows x64 用 §120 的原版目录与冻结回放。下例用[便携工具链](18-build.md#试玩构建与验收)的 PowerShell 环境，先按该节准备 `$bin`、`$python`、`$lib`、`$original`。`--build-from` 读取本机构建目标和宿主过程宏目录，以及该次 Cargo 构建脚本给出的本机库路径。`windows_runtime_probe.py --check` 不带 DLL 时只复核历史样本与舍入区间。

```powershell
& "$bin\rustc.exe" --crate-type cdylib --edition=2021 -C opt-level=3 -C linker=rust-lld.exe tests\support\windows_x87.rs -o "$lib\control.dll"
& $python -I tools\windows_runtime_probe.py --check --original $original --x87 "$lib\control.dll"
& $python -I tools\windows_path_probe.py --original $original --check-fields --build-from "$lib\libgw2_rebuild.rlib" --rustc "$bin\rustc.exe" --linker rust-lld.exe --candidate "$lib\paths.dll"
```

在两侧从同样的仓库根目录运行同一份 `replay_function_truth` Windows 测试程序，加 `--include-ignored --test-threads=1 --nocapture`。分别把进程变量 `GW2_WINDOWS_POINT_CW` 设为 `027f`、`037f`，`GW2_WINDOWS_POINT_TRACE` 指向各自全新的本地文件。每次均须先确认该次测试通过。把本地文件放在同一机器后用 `python re/tools/windows_replay_compare.py LEFT RIGHT --replays .reference/replays/gw2-replays-snapshot/replays`。比较器核对事件顺序和双方所有者，拒绝截断、控制字漂移或尾随字节。原始点列不入库。

## 138. 缺少生命记录时的显示与命中

〔观测〕C-06 的关键在于谁读取生命表。Linux 2.0.60 的 `0x454950` 对存活、死亡、无记录依次返回 1、0、2。§18 的轮转取低位，`EntityDrawer::draw` 在 `0x4b3199` 查询后于 `0x4b32e2` 判断整个字节是否非零。该分支涉及准备环，精灵和名字另用场景检查。

〔逐位〕复跑 §64 的双客户端房间。71 从 (−4, 0) 发射 `0`，75 在 (0, 0)，半径 0.5。只改变对 75 的 `0x454b40` 写入。`fixtures/removal_truth.jsonl` 第 1、13、14 行从实际查表结果生成初始 `LifeInfo`，返回 2 时省略该事件。

| 对 75 的写入 | 原版命中 (实体, 点下标) | 原版后续死亡通知 |
|---|---|---|
| true | (75, 374) | tick 172 |
| false | 无 | 无 |
| 不写 | 无 | 无 |

〔逐位〕已经交给计算器的射手需单独处理。`fixtures/evolutionator_truth.jsonl` 的 `direct`、`target_dead`、`target_missing`、`owner_dead`、`owner_missing` 在 Linux `0x3c2bc0` 与 Android 原版均得到 51 点、同一轨迹摘要。目标死亡或缺项时没有命中，射手死亡或缺项时仍命中 102，点下标为 2。此处固定了出手者，不能用来推断轮到谁。`turn_manager_truth.jsonl` 的 `missing-life` 两模式均未发布新射手，模式 0 查询仍能读到原游标 223。

〔观测〕在临时目录复制 `1782640359`，保持其他事件顺序，分别让原版与复原端在 Godot 无头模式打开回放、跳到下一检查点。两次各等 24 帧，逐项比较 `visible` 和 `is_visible_in_tree()`。原始初值是 tick 15 的 348、350 各两条 true，后续只有 tick 3515 的 350 为 false。两端各层读数相同。

| 输入 | 士兵 348 的三层与名字 | 靶 350 |
|---|---|---|
| 原回放 | 均显示 | 显示 → 隐藏 |
| 删去五条生命记录 | 均显示 | 始终显示 |
| 初值均改成 false | 均隐藏 | 始终隐藏 |
| 只删初值 | 均显示 | 显示 → 隐藏 |

〔观测〕冻结的 401 份回放中 6,588 条 `LifeInfo` 都含布尔 `alive`。按文件顺序合并相邻相同 tick，在组末检查有位置且尚未移除的实体。7 份回放中 22 名士兵在 `Setup` 先有位置，1 到 18 tick 后才有第一条生命记录，12 条为 true、10 条为 false。没有此类缺项延续到移除或文件结束。〔未知〕自然联机战斗中全程缺记录的情形、字段本身缺损的报文和像素输出未由此验证。

离线碰撞输入要求位置和显式存活，移除后清除旧状态。旧版 `ReplayState::canonical` 摘要保留已移除行，缺生命记录的显示位记为 1，不能用这个字段判断能否被击中。逐发分析工具在本次出手处截取输入，预测器不把后续实录的死亡当作计算结果。

```bash
.reference/venv/bin/python re/tools/removal_oracle.py --check
.reference/venv/bin/python re/tools/evolutionator_oracle.py --check
.reference/venv/bin/python re/tools/turn_manager_oracle.py --check
python3 re/tools/entity_replays.py --snapshot .reference/replays/gw2-replays-snapshot/replays
python3 re/tools/replay_scene.py --check --check-life
python3 re/tools/test_replay_life.py
cargo test --offline --test replay_removal_truth
```

## 139. 终局的队伍表、生命表与胜方字节

〔观测〕冻结目录有 401 份回放和两份清单。解压后 217 份各有一次 `GameStateInfo(EndingGame)`，每次都在文件末尾。21 份含 `TurnLimitInfo`，380 份没有这条记录。只有 `1782641048` 在结算时已达到记录的上限，最后一靶也已死亡，原版判第一队获胜。此样本同时满足两条结束条件，单独测试上限见 §23.1 和[战役轨迹](15-target-life.md#41-胜负判定唯一规则)。

〔逐位〕每份回放各建一个 Linux 2.0.60 原版客户端，先查空生命表，`0x473520` 返回两位 0。按原有顺序输入 `PlayerInfo`、`SoldierInfo`、`TargetInfo`、`TeamInfo`、`RemoveTeam`、`LifeInfo`、`EntityRemoved`、`TurnLimitInfo`、`TurnCountInfo` 和最后的 `EndingGame`。原版 `0x5041b0` 解码，`0x504500` 回读事件后逐字段核对，再经 `0x3e2830 → 0x3d3630` 分派。通过 `0x3c2120` 和 `0x454950` 逐项读出两表，复查 `0x473520` 返回值及 `0x4780c0` 写到状态对象 `+287` 的字节。

| 结算时仍有活实体的队伍 | 结果字节 | 回放数 |
|---|---|---:|
| 仅第一队 | 0 | 129 |
| 仅第二队 | 1 | 64 |
| 均无 | 2 | 24 |

〔逐位〕`fixtures/replay_endings_truth.jsonl` 保存 217 组输入时刻和实读字段。Rust 客户端和离线工具分别从表项重放、从冻结文件读到结算，两次核对的 1,623 条队伍记录、1,405 条生命记录、存活位、胜方、回合数和上限均一致。离线 `Team::id()` 用 1/2，映射回原版 0/1 比较，平局字节 2 对应离线无胜方。

〔观测〕45 份终局含靶，172 份不含靶。18 份结算时队伍表只剩一方。按每局中的实体分别计，454 个玩家有队伍却没有生命记录，236 条生命记录已无对应队伍（158 活、78 死）。例如 `1782640359` 中 347 是玩家，349 已移除，第一队仅 348 有存活位。旧脚本从队伍和外观补 true、把移除记成死亡，旧测试又手抄了不同的角色名。修正后每队存活数不变，测试直接读取原版表和修订的 `test_expectation_truth3.tsv`。

〔逐位〕另在 §138 第一间原版房间只追加 `RemoveTeam(75)`。队伍查询由 1 变成 2（无），生命仍为 1，命中点下标仍为 374，死亡仍在 tick 172。离队不等同于移除实体，胜负统计与碰撞输入须分开处理。

〔未知〕本实验取回放已发布的生命记录，不驱动定时死亡队列或逐 tick 物理，不证明各局真实网络时序。胜方字节来自原版客户端状态，回放没有独立的胜方报文。两队都无活实体也不能推出死亡发生在同一 tick。

```bash
.reference/venv/bin/python re/tools/replay_endings_oracle.py --check
.reference/venv/bin/python re/tools/gen_test_expectations3.py --check
.reference/venv/bin/python re/tools/removal_oracle.py --check
cargo test --offline --test win_rule --test replay_removal_truth
cargo test --offline --test replay_endings_truth -- --include-ignored
```

## 140. 类注册入口与回调表

后续按原版具名路径复核四个入口的模块归属，见[§245](#245-节点所在模块与障碍局部更新)。

〔观测〕2.0.60 的 12 个类各有 4 个 `__inner_init` 和 2 个注册驱动。每个类有 3 个入口向注册表各追加一条 120 字节记录，另一个向两张函数表各写入一个回调。[逐类地址](../fixtures/gdext_registration.tsv)按类名和实际作用配对。Linux、Android 使用 ELF 虚地址，Windows 使用含映像基址的 VA，macOS 使用未滑动的 vmaddr。Windows 和 macOS 的初始化函数按地址调用，没有校验系统加载次序。

| 原版记录 | 取得类名后的检查 |
|---|---|
| `Struct`，标签 0 | `+56/+64/+72` 分别为默认虚方法查询、属性登记、释放。Linux 的 `GraphwarButton` 经 `0x40e610 → 0x4e4ac0` 登记两个属性和四个访问器。 |
| `InherentImpl`，标签 1 | `+8/+16` 为方法与常量的登记入口和 RPC 登记入口。执行前者，核对读到的两个长度、仍持有的锁和实际调用的两个地址。 |
| `ITraitImpl`，标签 2 | `+16/+24/+64` 为创建、重建和虚方法查询。两种 Mac 架构的泛型符号都保留了具体类名。 |

〔观测〕Linux 原版执行到引擎登记边界，25 个方法的名称、参数名和两种分派指针与 [ClassDB 对照](../fixtures/classdb_bindings.tsv)相符。其余四份原版在方法和常量回调入口截停，核对具名派发函数及表中目标。单线程模拟提供内存分配、随机源和所需的系统同步接口，未检验竞争、异常展开或平台加载器。本文使用本地 godot-rust 的类型名描述布局，未由此推定原版依赖提交。

〔观测〕`GraphwarPlane` 四项共用 `:68:1`。`0x4bc6b0` 登记 `0x40e620`，对应 Android `0x4c21c0`。`0x4bcab0` 写 `0x9c0e48` 内的两个向量，对应 Android `0x4c2000`。原先按地址升序配的这两项颠倒。Linux `0x4b2260` 先调 `0x4d9b00` 登记 `on_resized`，`0x4b23e0` 后调空回调 `0x4d9820`。表中有一个空回调与表长为零可以由这条路径区分。

〔观测〕改动前的 Linux 玩家版（`415044c`）有 46 个项目初始化入口，产生 35 条记录。`AxisDrawer` 仅有 Struct 和 ITraitImpl。两个诊断用计数器仍可独立编译，将正式 `#[godot_api] impl AxisDrawer {}` 留在类上后，从玩家版实际 `.init_array` 取得 48 个入口，得到 36 条记录。12 组方法及常量的派发顺序、回调是否直接返回均与 Linux 原版一致。登记后的接口另用 Godot 检查。未对所有回调体作等价声明。

[C-10](CONFLICTS.md) 的执行配对覆盖 Linux 72 个起点。保留 8 条原有唯一锚，替换 64 条歧义候选，统一归入原有 `na:gdext-glue`，不计入 F1。历史候选表与 [T80 静态记录](../fixtures/f3_rest_anchors.tsv)保留。原先五份 Rust 调用点枚举会把互斥分支一起执行，现由真实宏和上述原版、玩家版检查取代。

```bash
.reference/venv/bin/python re/tools/classdb_sites.py --check
.reference/venv/bin/python re/tools/gdext_registration.py --check
# 指向保留符号的 Linux release 玩家版
.reference/venv/bin/python re/tools/gdext_registration.py --check --player .gw2-build/client/libgw2_rebuild.so
python3 re/tools/classdb_scene.py --check --exact --client .gw2-build/client
python3 re/tools/test_batch4_accounting.py
```

## 141. 默认虚方法与类实现的查询

〔观测〕承接 [§140](#140-类注册入口与回调表)，分别执行 Struct 的 `default_get_virtual` 和 ITraitImpl 的 `get_virtual`。以本机 Cargo 锁定的 `gdextension-api 0.5.1` 内 Godot 4.7 数据为输入，取这 12 个类的所有基类及祖先所列虚方法的并集，共 31 个名称。每份镜像查询 `12 × 2 × 31 = 744` 次，再把签名哈希最低位取反逐项重试。探针代入 `StringName` 的拼写，经各镜像自身的格式化写入函数生成字符串。两端查询和字符串的释放执行各自的指令。

〔观测〕Linux、Android、Windows 及 macOS 两种架构原版都返回 [42 条非空结果](../fixtures/gdext_virtuals.tsv)，错误哈希全部返回空。Linux 每个地址都能对回独立取得的 [ClassDB 包装函数](../fixtures/classdb_bindings.tsv)。

| 查询入口 | `_ready` | `_process` | `_draw` | `_gui_input` | 其余 27 项 |
|---|---:|---:|---:|---:|---:|
| 默认 | 12 | 0 | 0 | 0 | 0 |
| 类实现 | 12 | 11 | 6 | 1 | 0 |

〔观测〕以 `GraphwarRootNode` 为例，Linux `0x40e250` 对 `_ready` 返回 `0x39f1a0`，`0x40cdc0` 返回 `0x3aaa60`，二者对同签名的 `_enter_tree` 都返回空。两条 `_ready` 记录来自分别查询两个入口。仅凭查询结果无法确定一帧的调用次数。

〔观测〕`aec502e` 的 Linux 玩家版仅多出根节点的 `_enter_tree`。该回调为测试修改窗口大小。去掉它后，直接在 64×64 的无窗口测试窗口挂载全场景，音频回放检查曾崩溃。由脚本先设为 1920×1160 后，55 项音频回放检查通过。测试和构建脚本现负责设置小于 100 像素的无窗口视口，常规启动不增加虚方法。新版玩家版与五份原版按类、入口、方法和签名逐项相符。此次只核对返回目标的有无和 Linux 原版包装入口，未逐一比对所有回调体。

```bash
.reference/venv/bin/python re/tools/gdext_virtuals.py --check --player .gw2-build/client/libgw2_rebuild.so
python3 re/tools/classdb_scene.py --check --exact --client .gw2-build/client
python3 re/tools/live_replay_check.py
```

## 142. 协议枚举与事件载荷分派

〔观测〕[原版执行记录](../fixtures/enum_codecs.jsonl)把[§111](#111-各端事件解码与空值)的外层方法与内部 serde 入口分开。Linux 的 `GraphwarEvent` 解码分派在 `0x504a80`，读取变体名经过 `0x37f560 → 0x506c60`。编码时 `0x504554` 调用 `0x504640`，后者用跳转进入各载荷写入器。只查 `call` 会漏掉这 74 条路径。

〔观测〕[探针](../tools/enum_codec_oracle.py)对照 2.0.60 的 Linux 和 macOS 两种架构。八张名称表共有 102 个名字。三份原版分别执行字段名解码器，五张表另有独立的字符串访问器。74 个标准事件各自只进入一个载荷读取器和一个写入器。Linux 写入目标与[原字段统计](../fixtures/protocol_field_recount.tsv)末列逐项一致，macOS 符号保留了 `deserialize_struct` 和 `serialize_newtype_variant` 的具体类型。

〔逐位〕74 份标准输入的成功首字和重新编码的 JSON 在三份原版上一致。`GameInfo` 的首字是字符串容量。失败首字按平台分别核对，Linux 为 `0x800000000000004a`，macOS 为 `0xffffffffffffffff`。新探针在 macOS 直接调派生方法，完整事件的接收和输出另走各平台公开方法核对。

| 新增输入 | 接收 | 拒绝 | 核对项 |
|---|---:|---:|---|
| 七个值枚举嵌入事件 | 84 | 98 | 原名、首字符转义、单键对象、大小写及错误值 |
| 74 个事件的外形变化 | 148 | 360 | 转义事件名、嵌套未知字段、重复事件键、裸名、大小写、长数组及非空载荷的短数组 |

〔逐位〕上述 690 份输入经 2.0.60 五份原版及 macOS 2.0.53、54、57 共六份历史镜像的事件解码器，每份得到相同的接收判定和成功输出字节。原有 1,380 条字段变化另计。〔未知〕未测的任意 JSON、网络分帧和历史版本的内部方法边界不在这项结论中。

〔观测〕相对 `1d0031d`，Linux 全局表改判 215 行，含 22 个派生入口、148 个 serde_json 特化及 45 个 FDE 内切段。44 个切点落在实跑指令内部，例如 `Tick` 的 `0x504c0d` 位于 `0x504c0b` 开始的六字节 `jne` 中。`0x513fd2` 刚好在指令边界，`FunctionUpdateRequest` 从 `0x513fcf` 顺序进入此处，写回长度并返回。静态核查见[起点判据](../tools/enum_codec_sites.py)。原有 324 条待查线索中排除 75 条，其中区域推断 47 条、邻居传播 28 条。保留 13,263 个起点和 546 个实现入口。

```bash
.reference/venv/bin/python re/tools/enum_codec_oracle.py --check
.reference/venv/bin/python re/tools/event_platforms.py --check --history
cargo test --offline --test enum_codec_truth
```

## 143. 历史台账复核与 248 条候选清底

〔观测〕本节汇总对历史台账与 `f18416c7` 基线 `re/fixtures/global_triage.tsv` 全部 `248` 条 `real-missing` 候选的逐条机器核查结果（Linux 2.0.60 ELF FDE / `.rela.dyn` GOT 与虚表槽 / `.rodata` 常量 / Android・Windows・macOS 符号表与 5 份既有 Unicorn 探针）。按 `AGENTS.md` 证据分层，本节所有符号归属、边界核对与调用观测均严格标为**观测**（`逐位`仅保留给既有的输出/常量位型对拍）；冻结 527 分母（`F1=426 / F2=0 / F3=101 / B=426/426`）、`M8`、`T172-E2`、`C-20` 与 `C-23` 全部保持不变。

| 复核主题 | 覆盖范围 | 核查结论（均属观测） | 留白 / 冻结护栏 |
|---|---|---|---|
| **6 条依据偏薄补强** | `na_ledger_full.tsv` 6 行（`0x3f11e0`/`0x4f5450` `real-missing`，`0x41a9d0`/`0x41ab40`/`0x4600e0`/`0x4602f0` `na:std-mono`） | 6 行均因仅走 GOT 间接调用与浮点/跳转表常量而未触发直接 `call rel32`/ASCII 串标记。补入实测 `被调者(GOT)`、主调者、`rodata` 浮点表与 macOS 符号（`sort4_stable`/`median3_rec`），并同步后 4 行至 `f3_triage.tsv:L62,63,68,69`；**0 改判**，两台账均达 ≥3 标记、`--stats` 零警告。 | 0 裁决变更；`f3_triage.tsv` 行号与类别不变（`M8` 通过）。 |
| **12 条 `unknown` 复核** | `na_ledger_full.tsv` 7 行（`T82:148–156`）+ `denom_outside.tsv` 5 行（Android `>0x800`） | `na_ledger_full` 中 5 条盒装闭包/shim（`0x4c5c00`/`0x4c5cb0`/`0x4c5d60` `connect_entry_buttons` 事件标签 `0x10`/`0x11`/`0x0c`；`0x5153f0`/`0x520100` `subscribe_to_event_with_id` 同虚表 `0x961fa8` `FnMut`/`FnOnce`）均为 `real-missing`（已在 `F1`）；`denom_outside` 5 条 = 2 `na:macro-derive`（`0x3b0bd8` `clap::Args`、`0x46b9f8` `GraphwarEvent::__FieldVisitor`）+ 3 条已进 527 `F1`（`0x3db8a8↔0x4661a0`、`0x4820a8↔0x44e8f0`、`0x4cef94↔0x4d2600`），**`ΔX = 0`**。 | **`0x4eb86a`**（`MathFunction::remove_offset` `0x4eb830..0x4eb920` 指令立即数字节 `0xfd`）与 **`0x4eccb3`**（`to_string_recursive` `0x4ec160..0x4ed66e` 内部目标 `+0xb53`）依 `T172-E2` 必须保留 `unknown`，防止误删 2 个已实现方法；另记 `0x520100` 旧表残余错误 `fp_name`。 |
| **C-08 与 `fc hyb:*` 裁决** | `hybrid_names_conflicts.tsv` 202 行 + `function_coverage.tsv` `hyb:*` 64 行（交集 2 行：`0x4ebbe0`/`0x519840`） | 归档 [c08_adjudications.tsv](../fixtures/c08_adjudications.tsv) 共 **261** 条确定性裁决（全标 `观测`）：`fc hyb:*` **64/64**（63 确认，**纠正 1 条**：`0x3caa20` `hyb:未知` 非 `request_update_function`，实为 `Vec<u32>::retain::<request_fire_function::{closure#0}>`、macOS `0xda230`，`F3`/`na:std-mono` 不变；527 内其余 175/176 已正确）；C-08 **199/202**（527 内 `114/114` + 外 `85/88`：`93 order` / `92 fp` / `13 third` / `1 not_a_func_start` 即 `0x4efc81` 实为 `0x4efc80..0x4efd70` 字节 `+1` 误切；原 `adopted_mode` 误选 91/199）。Wave F 对其中 10 条 FDE 边界、Location 与偏移描述完成独立 ELF 复核并拆出结构化校验列（`fde_start/fde_end/fde_size/locations/got_slots/callers`），10 条符号裁决均维持不变，详见 [§146](#146-wave-f-机器证据复核历史勘误与台账校验器)。 | **3/202 条 C-08 诚实保留未定型**（已排除于归档表）：`0x52da20`（`hyper`）、`0x52fb80`（`tokio::sync::oneshot`）、`0x537c80`（5 B `std::io` 虚表尾跳 thunk），两侧 `graphwarrust` 候选均证伪但精确单态化未定。 |
| **`shared_entries.tsv` 复核** | 当时 31 组 / 146 条 `F1` 共用落点，现值见[§72](#72-绘制事件与共享源码落点) | 与 `function_coverage.tsv` 多址 `F1` 1:1 吻合（`65 generic` / `19 method` / `22 closure` / `22 fn-mut` / `15 fn-once` / `1 retain` / `2 registration [C-23]`），全部 146 址均为真 FDE 起点，**0 条隐藏独立原版助手函数**；7/26 非泛型组无 527 内独立父 FDE。 | 冻结口径不对称项（`0x444fd0` `HashMap::retain` vs `0x3caa20`、`C-20`、`C-23`）保持不动。 |
| **248 条候选清底** | `f18416c7` 基线 `global_triage.tsv` `real-missing` 248 行（`1 L3-str` + `136 L4-prop` + `111 L5-region`） | 归档 [triage_248_audit.tsv](../fixtures/triage_248_audit.tsv)（`248/248` 标 `观测`，`0 unknown`）：**`3 confirmed-game-fn`**（`#075 0x4581d0` Broker 地址获取助手〔已过 `broker_address_oracle.py`；`broker_output_oracle.py` 另证 stdout/sret `逐位`〕、`#215 0x4f8770` `GraphwarPlayerScreenControl::new`〔macOS `0x67770`，分配 `0x38` B 并调 `0x4f8990` `unlock`〕、`#219 0x501d50` `drop_in_place<TimeProbe>`〔阈值 `0x19fdc0=0.005`，`always_print` `+0x28`〕）；**`17 confirmed-fde-split`**（均落于 12 个 drop-glue / `Weak::drop` FDE 内）；**`228 confirmed-std-or-3p`**（`49 drop-glue`、`35 vtable-shim`、`25 any::type_id`、`18 godot-core`、`15 siphash`、`23 hashbrown`、`12 MutexGuard::drop`、`10 FromIterator`、`9 serde_json`、`7 clap`、`6 alloc`、其余 19）。`global_triage.tsv`（`245 real-missing`）↔ `triage_248_audit.tsv`（`248 = 245 + {0x4581d0,0x4f8770,0x501d50}`）↔ `global_triage_entries.tsv`（`131`）三表地址连接由 `re/tools/check_evidence_ledgers.py --check` 自动核验（见 [§146](#146-wave-f-机器证据复核历史勘误与台账校验器)）。 | 显式保留 5 条边界项（2 条派生 `#050 0x3e8a60` `GraphwarEvent::clone`、`#227 0x518a10` `TimeMode::serialize`；3 条内联游戏闭包/子串的 std 迭代器 `#015 0x3be540`/`#019 0x3bf620`/`#051 0x3e90f0`，父方法均已 `F1`）；`0x4581d0` 原名 `get_global_server_address` 仍属〔推断〕，无符号的泛型内层 `T` 均不强猜；范围与三表连接校验不替代逐条语义复证。 |

〔观测〕随后在 [global_triage_entries.tsv](../fixtures/global_triage_entries.tsv) 合流登记 **5 项 Unicorn 实跑验证的独立入口**（`L6-entry` / `entry:no-loc`）：`0x4581d0`（`graphwar_server_broker_handler` Broker 地址获取助手，原 `L3-str`，[broker_address_oracle.py](../tools/broker_address_oracle.py)）、`0x4b3ff0`（`EntityDrawer::init`，原 `L-none`，[entity_drawer_init_oracle.py](../tools/entity_drawer_init_oracle.py)，同时修正我方 `EntityDrawer::init` 脏标记）、`0x4c4ba0`（`GraphwarSetupControl::on_visibility_change`，原 `na:gdext-glue`，[setup_visibility_oracle.py](../tools/setup_visibility_oracle.py)）、`0x4f8770`（`GraphwarPlayerScreenControl::new`，原 `L4-prop`，[player_screen_new_oracle.py](../tools/player_screen_new_oracle.py)）与 `0x501d50`（`TimeProbe::drop`，原 `L4-prop`，[time_probe_drop_oracle.py](../tools/time_probe_drop_oracle.py)，同步在 `GraphwarFunctionInput::process` 补回 `TimeProbe`）。重算 `global_triage.tsv`（13,263 起点）后，`implemented` 由 `549` 升至 **`554`**（`426 F1` + `126 entry:no-loc` + `2 entry:split-loc`），`real-missing` 由 `248` 降至 **`245`**（`0 L3-str` + `134 L4-prop` + `111 L5-region`，恰余原 `triage_248_audit.tsv` 中的 `17 confirmed-fde-split` + `228 confirmed-std-or-3p`），`unknown` 由 `2898` 降至 `2897`，`na:gdext-glue` 由 `1447` 降至 `1446`；冻结 527 分母与 `triage_248_audit.tsv` 历史归档均保持不变。

```bash
python3 re/tools/function_coverage.py --stats
python3 re/tools/function_coverage.py --check
python3 re/tools/shared_entries.py --check
.reference/venv/bin/python re/tools/gdext_registration.py --check
.reference/venv/bin/python re/tools/gdext_virtuals.py --check
.reference/venv/bin/python re/tools/module_container_oracle.py --check
.reference/venv/bin/python re/tools/weak_specializations.py --check
.reference/venv/bin/python re/tools/graphwar_nodes_oracle.py --check
.reference/venv/bin/python re/tools/broker_address_oracle.py --check
.reference/venv/bin/python re/tools/entity_drawer_init_oracle.py --check
.reference/venv/bin/python re/tools/setup_visibility_oracle.py --check
.reference/venv/bin/python re/tools/player_screen_new_oracle.py --check
.reference/venv/bin/python re/tools/time_probe_drop_oracle.py --check
.reference/venv/bin/python re/tools/entity_ring_oracle.py --check
```

## 144. 战役回合上限实测与攻略第五章边界函数探针

本节记录两项面向原版 Linux 2.0.60 二进制（`libgraphwarrust.so` sha256 `9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187` 与 `Graphwar.pck` sha256 `24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a`）的可复跑受控实验，全部临时目录与截图均隔离在独立临时目录，不触碰冻结回放目录。

### 144.1 战役回合上限耗尽弹窗、自动退回与重开流程（实验 A）

〔观测〕`re/tools/phase5_campaign_turnlimit_exp.py` 在隔离用户目录下联跑两套原版实验并将真值归档至 [phase5_campaign_turnlimit_truth.jsonl](../fixtures/phase5_campaign_turnlimit_truth.jsonl)（5 行，sha256 `827438cd5ad4aa5339c28a1dc3909d5d1d0864664903db3472e6624fabd72320`）：

1. **Unicorn 原版服务端状态机**（`0x4759f0` / `0x4780c0`，2 组）：`level_7`（`turn_limit=1`）提交 1 发 `sqrt(x)`、`level_1`（`turn_limit=5`）连交 5 发 `sqrt(x)`。两例均在用尽回合上限时测得两队均存活（`teams_alive=[1,1]`）、`at_limit=true`、`winner_byte=1`（`Team2`）、`phase=6`（`EndingGame`），且 `back_to_setup_tick = ending_tick + 300`（`phase` 在 `back` 仍为 6、`back + 1` 切回 `1`/`Setup`，耗时恰为 301 tick）。
2. **Xvfb 1920×1160 OpenGL3 原版活体客户端**（3 组：`level_7` `sqrt(x)` 自动退回重开、`level_7` `±20*x` 手点退出重开、`level_1` 5 发 `sqrt(x)` 自动退回重开）：
   - **倒计时与偏移标签**：`level_7` 的 `TimerLabel` 由 `"  1  "` 降为 `"  0  "`，`level_1` 逐回合依次显示 `["  5  ", "  4  ", "  3  ", "  2  ", "  1  ", "  0  "]`；输入 `sqrt(x)` 时右下 `OffsetLabel` 实时显示 `" + NaN "`。
   - **结算弹窗文案与图标**：`EndGamePopUp` 覆盖棋盘居中显示（`Panel` 矩形 `[483, 235, 956, 691]`），子节点仅含 2 个 `Label`（`SelfVictoryLabel="YOU lOST"`、`TeamVictoryLabel="Team 2 Victory!"`）与 0 个 `RichTextLabel`，无额外回合上限提示文本。因打靶关 Team 2 无玩家条目，`0x3da130` 走实体兜底路径仅打开 `VictoryPlayerContainer1` 并加载 `SkinIcon = res://skins/target.svg`（`FaceIcon`/`HatIcon` 为 `null`，2–10 槽 `visible=false`）。三组随机生成地图下，`EndGamePopUp` 面板内部裁剪区 `[495, 247, 932, 667]` 的 RGBA 像素哈希完全一致（sha256 `ed79d783fbf35bbade6898965eb14af2c6a4048c9b7dba7a048d9244a398d5ca`，含 1,381 红 / 6,928 蓝靶标像素与 6,056 白色文字像素）。
   - **按钮与退出/重开流程**：弹窗内**不存在 `Restart` 或 `Next` 按钮**，仅有左上角 `ExitButtonContainer` 下的 `ClipButton`（`input_text=""`）与 `LongPressButton`（`input_text="exit_play"`，图标 `res://return.svg`）。点击 `exit_play` 后 2 帧即退回 `Campaign`；不点击则在 290–293 帧（对应服务端 301 tick ≈ 5 秒）后自动退回 `Campaign`。两种路径下 `user://campaign.save` 保持不变（`level_6` / `level_0`）、下一关按钮保持隐藏。重开必须从 `Campaign` 重新点击关卡与 `start_level`：`level_7` 重进后 `TimerLabel` 复位为 `"  1  "`，因 `turn_count=0` 匹配输入框保留的上次记录而保留旧式且初始只读（与 §105.1 同源）；`level_1` 因末回合为第 4 轮（`0≠4`），重进后 `TimerLabel` 复位为 `"  5  "`、输入框清空且可编辑。

### 144.2 攻略第五章边界函数与自伤边界原版探针（实验 B）

〔逐位〕`re/tools/phase5_guide05_boundary_oracle.py` 使用真实 `libm.so.6@GLIBC_2.2.5`（避免 Python `math` 吞异常失真）在 Unicorn 中直调原版 Linux `MathFunction::new`（`0x4ed670`）、`evaluate_recursive`（`0x4eb9d0`）、`calculate_corrected_function`（`0x3c5c50`）、`calculate_path`（`0x3c2530`，`step=0.01`）与 `calculate_shot_results`（`0x3c2bc0`，`step=0.01`），结果归档至 [phase5_guide05_boundary_truth.jsonl](../fixtures/phase5_guide05_boundary_truth.jsonl)（64 行：22 条求值 + 37 条轨迹 + 5 条结算，sha256 `6492e2098cdaa153083fdeec9085516d52b5b2ec7e13ea96ac93b865ea535006`）。关键实测结论如下：

| 类别 | 原版输入与实测输出 | 结论 |
|---|---|---|
| 奇点与 NaN/±inf 哑弹 | `1/0`→`+inf`、`0/0`/`sqrt(-1)`/`sqrt(x)`（`x0=-10`）/`x^0.5`→`-qNaN`、`ln(0)`/`log(0)`→`-inf`、`exp(1000)`→`+inf`；经 `0x3c5c50` 与 `0x3c2530` 全部仅输出 1 点 `(-10,0)`；ODE 模式 `1/0`/`sqrt(-1)` 亦仅 1 点 | 起点非有限求值恒退化为单点哑弹〔逐位〕 |
| `1/x` 垂直渐近线 | 从 `(-10,0)` 起步：`1/x` 2,399 点停 `(-0.0662,-14.998)`、`0.001/x` 2,564 点停 `(-6.7e-5,-14.997)`、`0.00001/x` 2,572 点停 `(-1e-6,-14.993)`、`ln(abs(x))` 2,289 点停 `(-3e-6,-14.993)` | 二分自适应逼近并在 `x=0` 前撞下界 `|y|>15` 截断，不跨过极点〔逐位〕 |
| 阶跃、`atan` 陷阱与 sigmoid | `abs(x+5)/(x+5)` 仅 534 点停在 `(-5.003,0)`；`atan(x)` 在词法正则中被静默丢弃 `a`、按 `tan(x)` 解析（`x=1` 求值 `1.557407724655`），`atan(20*(x+5))` 仅走 `Δx=0.049`（1,503 点）即撞 `y=15`；sigmoid `2/(1+exp(-20*(x+5)))`（3,895 点）与 `k=100`（3,923 点）均平稳跨过 `x=-5` 至 `x≈25` | 证伪旧攻略「用 `atan` 近似阶跃」推断；`exp` 构造的 sigmoid 可完整穿场〔逐位〕 |
| `sqrt`/`tan` 修正与 `tan(pi/2)` | `sqrt(x)` 在 `(0,0)` 实得 2,735 点至 `(24.995,5.000)`（并非 1 点，旧注误将 `x0<0` 归因于导数无穷）；平移 `sqrt(x+1)`（2,692 点）与 `sqrt(x+26)`（从 `(-10,0)` 得 3,734 点）均穿场；`tan(x)` 从 `(0,0)` 得 1,535 点停 `(1.504,14.998)`，缩放 `tan(0.05*x)` 得 3,757 点穿场；常数 `tan(pi/2)` 因 `f64` 近似求值 `1.633123935319537e16` 经 `c` 抵消为 3,734 点水平线 | 平移定义域与缩放频率在原版采样器上均逐位成立〔逐位〕 |
| 边界裁剪与大幅/高频截断 | 水平线 `0` 起于 `(-10,15.0)` 得 3,734 点，`(-10,15.001)` 与 `(25.0,0)` 均仅 1 点；`100*sin(x)`（1,453 点，停 `x=-9.830`）、`-23.81*x`（1,613 点，停 `x=-9.370`）、`1000000*x`（1,573 点，停 `x=-9.999985`）均撞 `|y|>15`；`3*sin(50*x)` 达 20,001 点弧长上限停 `x=-7.899`；ODE `100*y` 1,401 点撞 `y=15`、`-0.5*y` 4,305 点趋 `0`、`y'` 3,734 点水平线 | 棋盘裁剪为闭区间 `[-25,25]×[-15,15]`，ODE 中 `y'` 恒 `0`〔逐位〕 |
| 自伤免疫与零首点保护（`0x3c2bc0`） | 射手 `101` 于 `(-10,0)` 发 `0`，重合敌方 `102`（`(-10,0)`）与贴身友军 `103`（`(-9.9,0)`）均在下标 `0` 命中、射手 `101` 未中；发 1 点 `sqrt(x)` 哑弹仍于下标 `0` 命中重合单位 `102`、对远端 `104` 记未命中 `dist=20.0`；三靶共线全部击中且轨迹继续至 3,734 点；同时回合对射双方均于下标 801 互杀 | 自伤免疫严格按 `entity_id`，无首点保护窗口〔逐位〕 |

〔推断〕`re/docs/guide/05-武器与技巧.md` 中的实战战术与胜率建议（队友误伤概率、多杀选型、穿洞实用性、对阵 Bot 及战役清场策略）未做实战对局对照，仍保持 `[推断]`；网格是否影响判定的负命题及 `01-对局规则.md` §9 #6 的实机 Frida 断点计数仍诚实保持 `[未知]`。

```bash
.reference/venv/bin/python re/tools/phase5_campaign_turnlimit_exp.py --help
.reference/venv/bin/python re/tools/phase5_campaign_turnlimit_exp.py --check
.reference/venv/bin/python re/tools/phase5_guide05_boundary_oracle.py --help
.reference/venv/bin/python re/tools/phase5_guide05_boundary_oracle.py --check
python3 re/fixtures/guide_debt_recount.py --check
```

## 145. Wave D 攻略 B 类欠账原版机器码与 Unicorn 取证

〔逐位〕`re/tools/waved_guide_b_oracle.py` 校验原版 Linux `.reference/game/libgraphwarrust.so`（SHA-256 `9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187`）与阳性 GOT 槽 `0x9bac98 → 0x3c2530` 后，在 Unicorn（绑定真实 `libm.so.6@GLIBC_2.2.5`）中直调相关原版入口并核对 ELF 字节，产物锁定至 [waved_guide_b_truth.jsonl](../fixtures/waved_guide_b_truth.jsonl)（37 行，sha256 `0c9c98545f32dcd5a52158a18334c702ea6528156a20d7bc853619c467675c2f`），覆盖并闭合 `re/fixtures/guide_debt.tsv` 全部剩余 7 条未做 `B` 类欠账（`B` 类 20/20 清零）并复核其余 8 条目标 `B` 类项：

| 组别与攻略章节 | 原版入口与核心机器码证据 | Unicorn 实测真值（`waved_guide_b_truth.jsonl`） |
|---|---|---|
| 括号保留与错配恢复（`02-函数与弹道.md`，T131 L402/L404） | `MathFunction::new`（`0x4ed670`）→ `PolishNotationConverter::reorder_recursive`（`0x4f5450` @ `0x4edd1f`）→ `evaluate_recursive`（`0x4eb9d0`）；`0x4f550c cmp r11,0x12`（`0x4f5520 inc eax`）与 `0x4f5512 cmp r11d,0x13`（`0x4f5518 dec eax`）仅维护有符号 `i32` 深度（`0x4f5533 cmp eax,r9d ; jge`），绝不将 tag 18/19 选作根或写入输出 | 13 组正常与错配表达式（`(x+1)*2`、`sin(x+1)`、`(x)`、`(x+1)(x-1)`、`x^2)))+24`、`((x+1)`、`)(x)`、`sin((x)))`、`()`、`x+2)3`、`x)))+24`、`x)`、`((x+1)*2`）中缀均含 18/19、最终前缀 **`prefix_has_paren=false`（13/13）**；多余 `)` 使深度降为负而不报错：`x^2)))+24` → `[3,8,0,C(2),C(24)]`（`x=3` 得 `33.0`）、`x+2)3` → `[6,3,0,C(2),C(3)]`（`15.0`）、`)(x)` 补隐式 `*` 于深度 `-1` 且左空 → `[6,0]`（`0.0`）、`((x+1)` → `[3,0,C(1)]`（`4.0`）、`sin((x)))` → `[14,0]`、`()` → `[]`（`0.0`）；直接向 `0x4eb9d0` 注入 tag 18 或 19 均于 `0x4ebbda` 触发 panic〔逐位〕 |
| 战役解锁按钮属性与 `level_n` 偏移（`03-关卡与战役.md`，T131 L237/L238/L392） | `show_hide_campaign_levels`（`0x418820`）遍历 `0..=0x14`，`0x418a10 cmp ebp,[rsp+0x34] ; setbe sil` 经 GOT `0x9ba978 → 0x8ab200` 调 `CanvasItem::set_visible`（`.rodata 0x29ef2d` `"CanvasItem"`、`0x29ef4c` `"set_visible"`、hash `0x9a2976c2`，不碰 `set_disabled`）；`load_current_level`（`0x3a3ec5..0x3a3edf`）与 `save_current_level`（`0x4186d2`）均以 `inc edx` 传入 `n + 1` | `load_current_level` 实测：`None` 与 `"level_20\n"` 传 `0` 仅显 `level_0`（1 关）；`"level_0"` 传 `1` 显 `level_0..=level_1`（2 关）；`"level_5"` 传 `6` 显 `level_0..=level_6`（7 关）；`"level_19"`（传 `20`）与 `"level_20"`（传 `21`）全显 21 关；`save_current_level` 单调覆写并以 `n + 1` 刷新（纠正旧台账 L392「前 `n+1` 关」差一表述）〔逐位〕 |
| 模式管理器偏移与 AI 分派/管理器/障碍/初始化（`04-AI与难度.md` L343/345/346/376/451 & `bot-行为说明.md` L241/282/283） | ① `GraphwarModeManager::new`（`0x5186c0`，`RcInner` 56 B、`self` 在 `+0x18`）：`0x51870b` 初写 `rc+0x30..+0x32 = [1,3,0]`（`time_mode`/`axis_mode`/`function_mode`）；`0x518530` 写 `rc+0x30`，`0x5185a0` 依次发 tag `45/46/48`；`next_turn`（`0x463da0` @ `0x464496`）读 `rc+0x30`；② `handle_turn_info_event`（`0x479520` @ `0x479af0`）读 `rc+0x32` → 闭包 `+0x80` → `0x4387bc` → `0x47a393` 分派 `0x51b440` / `0x51d080`；③ `0x479520` 经 `0x46ebe0` 整块克隆 600,000 B 掩膜，`0x51eb90` 写 `GraphwarFunctionEvolutionator[+0x50..+0x53] = [0, mode, !through, through]`；④ `0x47a300` 经 `0x3f27d0`（`mpsc::Sender::send`）送回结果，`handle_tick`（`0x4785f0` @ `0x478701`）无条件取 `&results[0]` 不重排，Vacant 存空种群、Occupied 写回整批种群；⑤ `ComputerPlayerManager` 为双层 `player_id → soldier_id` 表且无游标/`Vec`，`HashMap<player_id,(Vec<soldier_id>,cursor)>` 属 `TurnManager`（`0x4638f0` 游标初值 0、按到达序追加） | ① `send_all_info_events` 发 `[[45,3],[46,0],[48,1]]`，6 档 `time_mode` 在 tick 100 的截止增量逐档为 `1800/3600/7200/10800/18000/None`；② `rc+0x32 = 0/1` 分别实调 `0x51b440`（53 次评分、送 10 个体）与 `0x51d080`（11 次评分、送 1 个体）；③ 人工注入未排序 `[12.5, 500.0]` 实交下标 `0`（`"1.00"`），第 1 轮 `stored_pop_len=0`、第 2 轮 `stored_pop_len=2 / through=true`、第 3 轮取走 `pop_len=2`；④ `air_default` 得 `999999.91`（hits=1）、`wall_default`（计算器开关 `[0,0,1,0]`）得 `-1.09`（hits=0）、`wall_through`（`[0,0,0,1]`）得 `999899.91`（hits=1, count=2）；⑤ 目标 `(1,0)` vs `(12,-7.5)` 下 `mode=0`（15 候选）与 `mode=1`（10 候选）首代词元流逐位一致，仅评分因目标而异〔逐位〕 |
| Broker 端口与服务端绑定路径（`07-联机协议.md`，T131 L44/L282） | 全 `.so` 仅 1 处 `"42970"`（`0x1bdcc5` `BROKER_ADDRESS` 帮助串）及 2 处 `.rodata` u32（`0x2900c4`/`0x294854`）；`0x4581d0` 固定拉取 `.rodata 0x1c0f59` `"https://graphwar.com/graphwar_II_ip.txt"`；`game_server_thread`（`0x4500c0`）仅 2 处单次 `TcpListener::bind`：`None` 走 `0x4505ad → 0x3b69a0` 绑 `.rodata 0x1c14fe` `"[::]:0"`，`Some(p)` 走 `0x4506a4 → 0x3b67c0` 绑 `"[::]:<p>"`，无递增重试循环 | `0x437ce0` 对缺端口 `"127.0.0.1"` 或 HTTP 失败均不建连、无 42970 回退；`0x438830 → 0x4500c0` 在 `port=None/0/9876` 与 `9876+EADDRINUSE` 四种情形下均严格仅调 1 次 `bind`（`"[::]:0"` / `"[::]:9876"`），端口占用时立即上报 `"Address already in use (os error 98)"` 并退出〔逐位〕 |

〔推断〕攻略中其余 C 类战术建议、未观测时序/真帧与负命题条目仍保持原档不动（`re/fixtures/guide_debt.tsv` 保持全部 226 行原始索引，仅更新经本次机器码验证闭合的 `B` 类行处置）。

```bash
.reference/venv/bin/python re/tools/waved_guide_b_oracle.py --help
.reference/venv/bin/python re/tools/waved_guide_b_oracle.py --check
python3 re/fixtures/guide_debt_recount.py --check
```

## 146. Wave F 机器证据复核、历史勘误与台账校验器

### 146.1 C-08 十条 FDE 边界、Location 与字段偏移逐项复核

〔观测〕对锁定原版 Linux 2.0.60 `.reference/game/libgraphwarrust.so`（SHA-256 `9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187`）以 `readelf -wf`（`13,430` 条 FDE）、`objdump -d -Mintel` 与 `re/tools/loc_xrefs.py`（阳性对照：GOT `0x9bac98 → 0x3c2530`、Location `0x4ed670 → src/math_function.rs:75:10`、RIP-rel `lea` `0x454770 → 0x454420`）逐条重审 [c08_adjudications.tsv](../fixtures/c08_adjudications.tsv) 中 10 条边界/依据偏差项。下表全部地址为 ELF vaddr（左闭右开）；10 条符号裁决本身均维持成立（`0x3caa20` 维持 `corrected`，其余 9 条维持 `confirmed`），不按边界勘误数改动冻结覆盖率分母：

| 原行 | 起点 | 旧表终点 | 原版 FDE `[start,end)`（长） | 精确 FDE 内 `src/*.rs` Location | GOT 槽与主调（直调 / 间接） | 关键机器码核实与修正 |
|---:|---|---|---|---|---|---|
| 28 | `0x3caa20` | `0x3caacc` | `0x3caa20..0x3cae46` (`0x426`) | `graphwar_game_state_manager.rs:658:60,:660:38` (`@0x3cada3..0x3cadce`) | 无 GOT；唯一直调 `0x4754c0` (`request_fire_function`)`@0x475514` | 真 FDE 完整包含 4 处 panic 路径 Location（旧终点误截）；`corrected` 为 `Vec<u32>::retain::<request_fire_function::{closure#0}>`（macOS `0xda230` / Android `0x3bc2cc`）维持成立 |
| 131 | `0x472400` | `0x472465` | `0x472400..0x472470` (`0x70`) | `graphwar_game_state_manager.rs:182:26` (`@0x472457`) | GOT `0x9bbef8` ← `0x499740` (`setup_level`)`@0x49be85` | 补全 unwind 尾 `0x472464..0x472470`；`0x472405/0x47240b` 写 `[rdi+0xc8..0xd0]` 并经 `0x9bac80 → 0x3d3530` 发 tag `0x39`（57 `TurnLimitInfo`）；Android `0x4a84dc` |
| 146 | `0x477fa0` | `0x478005` | `0x477fa0..0x478008` (`0x68`) | `graphwar_game_state_manager.rs:454:26` (`@0x477fef`) | GOT `0x9bb058` ← `0x3dee00` (`handle_client_remote_event`)`@0x3df21b` | 补全 `0x478003 call 0x94b340` 尾 3 B；`0x477fa5 mov [rdi+0x11e], sil` 写锁位（同步修正 `addr_pins.tsv:59` `+0xd4 → +0x11e`），发 tag `0x45`（69 `LockInfo`）；Android `0x4ae258` |
| 147 | `0x478010` | `0x4780b4` | `0x478010..0x4780be` (`0xae`) | `graphwar_game_state_manager.rs:203:26` (`@0x4780a5`) | GOT `0x9bb0b0` ← `0x3dee00@0x3e1a1c`、`0x499740@0x49bd22` | 纠正旧表误记 `:449:26` 与 `[rdi+0xd0]`：`0x47801a/0x478038/0x478040` 覆写 `[rdi+0x0..+0x18]`（24 B `String`，非 `+0xd0 self_weak` 或 `addr_pins.tsv:60` 旧记 `+0xb0`），克隆并发 tag `0x1d`（29 `GameNameInfo`）；Android `0x4ae2d4` |
| 180 | `0x4c1ae0` | `0x4c29a3` | `0x4c1ae0..0x4c1e3b` (`0x35b`) | 仅 `graphwar_texture_loader.rs:145:47` (`@0x4c1d41`) | 无 GOT；唯一直调 `0x3b0830` (`GraphwarRootNode::process_button_pressed`)`@0x3b2f8b` | 旧终点误跨过 `0x4c1e40 update_name`、`0x4c2140 update_rank` 进入 `0x4c27f0 on_text_change`；删除虚构 `graphwar_setup_control.rs:344..390`，改引 `re/tools/setup_control_oracle.py:185`（清 `ChatBox` `0x9ba908→0x8b2f10`、复位图标、隐藏 `ChatPopUp` `0x9ba978→0x8ab200`）与 Android `0x4c6878` |
| 260 | `0x515590` | `0x51599b` | `0x515590..0x515996` (`0x406`) | `graphwar_game_client.rs:84:22` (`@0x5158b7`)、`:222:26` (`@0x5158c6`) | GOT `0x9baa90` ← `0x3b0830@0x3b2b84,0x3b363a` | 去除末尾 5 B 填充越界；引 `.rodata 0x1c63cd` `"Server failed to start, cannot connect client."` 与 `0x1ad54b` 日志格式串，启服 `0x44f2b0`、建客户端 `0x9bc458→0x517690`、装录像器 `0x3d5260/0x469c70`、连服 `0x9bc460→0x518320`、重订阅 `0x514d80`；Android `0x407848` |
| 261 | `0x5159a0` | `0x515d4e` | `0x5159a0..0x515b24` (`0x184`) | `graphwar_game_client.rs:84:22` (`@0x515ab5`) | GOT `0x9baab0` ← `0x3b0830@0x3b3333`、`0x4f90b0` (`GraphwarLanVBox::process`)`@0x4f923c` | 旧终点误吞入 `0x515b30` (`GraphwarBackend::new`)；严格在 `0x5159a0..0x515b24` 内仅建客户端/录像器/连服/释旧端 `0x5215a0`/重订阅 `0x514d80`，无本地启服；Android `0x407b9c` |
| 262 | `0x516450` | `0x5164a7` | `0x516450..0x5164ab` (`0x5b`) | `graphwar_game_client.rs:152:22` (`@0x516483`)、`:152:49` (`@0x516490`) | 无 GOT；唯一直调 `0x3b0830` (`process_button_pressed`)`@0x3b1c93` | 补全 `0x5164a6 call 0x94b340` 尾 4 B，纠正主调名（`0x3b0830` 非 `process` `0x3a5760`）；调 `0x46aa50` (`get_module<GraphwarTickHandler>`)；Android `0x40891c` |
| 263 | `0x5164b0` | `0x516507` | `0x5164b0..0x51650b` (`0x5b`) | `graphwar_game_client.rs:152:22` (`@0x5164e3`)、`:152:49` (`@0x5164f0`) | 无 GOT；直调 `0x3a5760` (`process`)`@0x3a707a`、`0x3b0830@0x3b3f6c` | 补全 `0x516506 call 0x94b340` 尾 4 B；调 `0x46aea0` (`get_module<GraphwarGameRecorder>`)；Android `0x408994` |
| 265 | `0x518240` | `0x51831d` | `0x518240..0x518318` (`0xd8`) | `graphwar_game_client.rs:139:41` (`@0x5182ba`)、`:139:86` (`@0x5182c7`)、`:140:22` (`@0x5182d6`) | GOT `0x9baf38` ← `0x3d61a0` (`GraphwarReplayPlayer::inject_events`)`@0x3d6622/0x3d6658`、`0x518400` (`GraphwarGameClient::process`)`@0x518458/0x518499` | 去除末尾 5 B `int3` 填充越界；调 `0x46aa50` + `0x519840` (`GraphwarTickHandler::tick`)；Android `0x40a9bc` |

### 146.2 历史偏移勘误记录（保留 `re/annotations/*.md` 原貌）

〔观测〕核查 `master @ 670cee9f` 与 `gemini` 历史提交，确认：
1. `re/annotations/graphwar_game_state_manager.md`（从 `master @ 670cee9f` 原样迁移，L19 / L433 / L709–740 / L856–858）与生产断言 `src/graphwar_game_state_manager.rs:239,249,256` 本身记录正确（`game_name = +0x00`、`self_weak = +0xd0 / 208`、`lock = +0x11e / 286`）。历史归档 `re/annotations/*.md` 严格保持只读不动（`extract_annotations.py --check` 91/91 通过）。
2. 错误偏移出自 `gemini` 期间两次手工台账录入：提交 `af4ee3e6` 生成 [addr_pins.tsv](../fixtures/addr_pins.tsv) 第 59–60 行时将 `set_lock` 误写为 `[rdi+0xd4]`、`set_name` 误写为 `[rdi+0xb0]`；提交 `1790c5d0` 生成 [c08_adjudications.tsv](../fixtures/c08_adjudications.tsv) 第 147 行时将 `set_name` 误写为 `[rdi+0xd0]` 与 `:449:26`。两表与 `addr_pins.tsv:16`（`0x3caa20` 注释）现已同步更正为真实 ELF 偏移与范围。

### 146.3 跨平台 24 项助手台账与 `f134d7e0` 标题「671」澄清

〔观测 / 推断〕[cross_platform_helpers.tsv](../fixtures/cross_platform_helpers.tsv) 新增 `evidence_grade`、`target_2060_support` 与 `target_2060_counter_evidence` 三列，明确区分：
- **审计范围**。提交 `f134d7e0` 的标题沿用跨构建符号并集 671 项。该提交实际增改的助手有 24 项。修正 `EffectDrawer::clear_state` 的归属后，当前接入 20 项，另 4 项只见于历史路径。见 §232。
- 〔观测〕目标 2.0.60 有 3 项独立入口。`ServerBrokerRequestConnectionServer::{send_event,read_event}` 有 Windows 符号 `0x1801ab0b0`、`0x1801ab4c0`，`EffectDrawer::clear_state` 有 Linux 入口 `0x4eb2c0`。另 1 项 `GraphwarTurnManager::initialize_turns` 在 Linux `0x46f690` 和 Android `0x4a5b38` 有 11 处 `:200..255` 行号锚支持内联。
- **16 项历史推断内联的目标 2.0.60 正反证摘要**：① `ServerBrokerRequestConnectionServer::new` 在 Windows 2.0.60 `accept_connections` (`0x1801ab660`) 内联执行 `set_nonblocking(true)` + `Instant::now()` 且异常点 `0x1801ab8a1` 带 Location `src/server_broker_request_connection.rs:18:42`，但 2.0.60 无独立符号且客户端无服务端半部；② `process_events`/`get_event_discriminant`/`effect_info_event` 在 Linux 2.0.60 主调体（`0x4588d0`/`0x3d38f0`/`0x4e2d50`）保留与 `win_old` `panic_cold_explicit` 同列号的 Location（`:129:22`、`:454:17`、`:456:18`），但 2.0.60 无独立符号；③ `GraphwarLongPressAnimation::{start,stop}` 逻辑分别内联于 Linux 2.0.60 `0x4ef390`/`0x4ef6a0`，但无本模块 Location；④ 6 个 `*_manager::get_data` 在 Linux 2.0.60 `0x470eb0`（`0x471441..0x471760`）与 `0x479520` 均有 6 次对应 `lock inc`（`Arc::clone`）且 Windows/Android 2.0.60 保留全部 6 个 `Graphwar*Data`/`MutexGuard` 类型，但无独立 `get_data` 符号；⑤ `GraphwarRootNode::{get_texture_loader,get_player_config,get_graphwar_backend}` 对应 Linux 2.0.60 `+0x16a0/+0x16a8/+0x1668` 共享 `Rc` 读取（注意 `0x4f90b0` 内 `root_node:630:22` 属内联 `process_join_button_pressed` 〔[§114](#114-手动与列表入房)〕，不计作 getter 证据），但无独立符号；⑥ `GraphwarLanVBox::get_join_address` 在 Linux 2.0.60 闭包 `0x4f01c0`/`0x500070` 内联调 GOT `0x9bbbc0→0x457110` 与 `0x9bbbc8→0x458030`（[§49](#49-房间目录的连接与查表)），但全平台 2.0.60 均无该独立符号（`re/tests/graphwar_lan_vbox.rs:85`）。

### 146.4 自动化台账校验器与 1 字节负对照测试

〔观测〕新增 [check_evidence_ledgers.py](../tools/check_evidence_ledgers.py) 与单测 [test_check_evidence_ledgers.py](../tools/test_check_evidence_ledgers.py)，直接对照锁定 Linux 2.0.60 `.so` 校验：
1. `c08_adjudications.tsv`（261 行）结构化 `fde_start/fde_end/fde_size/locations/got_slots/callers` 及 `machine_evidence` 中的 `FDE=` 与 `src/*.rs:line`（含逗号简写续项）；
2. `triage_248_audit.tsv`（248 行）与 `global_triage_entries.tsv`（131 行）全部精确 FDE 边界与 `hard` 包含关系；
3. `global_triage.tsv`（`245 real-missing`）↔ `triage_248_audit.tsv`（`248 = 245 + {0x4581d0,0x4f8770,0x501d50}`）↔ `global_triage_entries.tsv`（`131`）三表精确地址集合连接；
4. `cross_platform_helpers.tsv`（24 行）四类计数与正反证字段完整性。后续另校验 19 个保留助手的定义和已登记调用行是否仍包含对应的方法名，不能仅据这一项确定接收者类型或编译后的行为；
5. 当时的单测包含 10 组正负用例，覆盖对 `fde_end` 改错 1 字节、`locations` / `machine_evidence` 行号改错 1 行、`got_slots`/`callers` 改错 1 字节及破坏三表连接时校验器与 CLI 子进程均必返回非零退出码（`1`）。

```bash
.reference/venv/bin/python re/tools/check_evidence_ledgers.py --help
.reference/venv/bin/python re/tools/check_evidence_ledgers.py --check
.reference/venv/bin/python re/tools/test_check_evidence_ledgers.py -v
```

## 147. Wave G Group E 同操作策略双端流程试点验证（原版 2.0.60 vs 复原玩家版）

〔观测〕本节沿用 [§144](#144-战役回合上限实测与攻略第五章边界函数探针) 的 Xvfb OpenGL3 实机驱动框架，提供可复跑双端流程对拍工具 [dual_end_pilot.py](../tools/dual_end_pilot.py) 与真值夹具 [dual_end_pilot_truth.jsonl](../fixtures/dual_end_pilot_truth.jsonl)（4 行，Wave M 集成复跑 sha256 `f3e04094bce47da9ad2c10ab74808caa0c1b106e01565eb3d0020104907e183e`），按**同操作策略流程（`comparison_mode = "same_policy_flow"`）**在同一 Godot 4.7.2 引擎（`Godot_v4.7.2-stable_linux.x86_64`）、同一视口（`1920×1160`）、同一软件渲染器（`Xvfb` + `--rendering-driver opengl3` + Mesa `llvmpipe`、`--max-fps 60`）、独立临时用户目录与强制回环隔离网络命名空间（`{n for _, n in socket.if_nameindex()} == {'lo'}`、`GW2_BROKER_ADDR=off`、`USER=USERNAME=pilot`）下，逐阶段实测对比以下两侧产物，全程不触碰冻结回放目录。因单人战役每局随机生成初始出生点，本工具明确区分随机初态下的**原始逐端观测**（`raw_observations`：`initial_entities`、`submitted_expressions`、`raw_offset_label`、`raw_timing`）与**约定可比流程字段**（177 项确定性结构/归一化字段），不将不同初态/斜率下的流程通过误述为“相同输入公式/偏移量等价”；固定初态与固定输入公式的严格同输入对拍另由永久工具 [dual_end_room_truth.py](../tools/dual_end_room_truth.py)（`identical_fixed_input`，见 [§149](#149-wave-i-复查缺陷闭环与固定输入双端对拍) 与 [§150](#150-wave-j-合并预检双端库绑定合同与结算候选原序闭环)）承担，真实服务端跨端互操作物理/回合/死亡对拍则由 [dual_end_physics_room.py](../tools/dual_end_physics_room.py)（`real_server_wire`，见 [§151](#151-wave-k-livegameclient-观测剥离与真实服务端跨端物理房间对拍)）承担：

- **原版侧**：未修改 Linux 2.0.60 `libgraphwarrust.so`（sha256 `9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187`）+ `Graphwar.pck`（sha256 `24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a`）。
- **复原玩家侧**：[dual_end_pilot.py](../tools/dual_end_pilot.py) 默认以 Cargo 增量构建玩家发布配置（`cargo build --frozen --release -p gw2-rebuild --lib --no-default-features --features player-build`），并在启动 Godot 前对候选库强制执行 **ELF64 x86-64 `ET_DYN` 头校验 + 拒绝已知原版 `ORIG_SO_SHA256` + `nm -D --defined-only` 精确两项导出门禁**（仅允许 `['__cxa_thread_atexit_impl', 'gdext_rust_init']`，拒绝任何携带 `gw2_*` 开发/研究导出的库），运行时进一步核验 `.gdextension` 解析路径、ClassDB 诊断符号缺席与 `/proc/self/maps` 实载映射（`runtime_maps_verified=True`），并将 `artifact_identity` 与场景结果分开打印/落盘。本轮 Wave M 集成实建库（便携工具链 `rustc 1.99.1`）sha256 为 `5e218d53d4bd9a44df79cb4793d762cfdc1dd05e224921a45c8b30a7a1807f56`，经 `build_client.stage_views` 与 `extract_assets.prepare_assets` 从同一份已校验 `Graphwar.pck` 解包并挂载到隔离 `client/` 临时目录完成 `--import` 后运行。

### 147.1 四组同操作策略流程场景与逐字段对拍汇总

每个场景均按严格时间顺序采样 9 个阶段（`boot` → `campaign_open` → `level_start` → `play_turns` → `endgame_popup` → `render_popup` → `return_timing` → `after_return` → `restart`，共 177 项约定可比流程字段），把每端的未归一化原始观测单独记入 `raw_observations`（`initial_entities`、`submitted_expressions`、`raw_offset_label`、`raw_timing`），由 `classify_input_parity()` 标出 `input_parity`（随机出生点均为 `same_policy_divergent_inputs`），并把约定可比字段上的偏离逐条保留在 `divergences`（首条即 `first_divergence`），绝不弱化断言：

| 场景 | 操作策略与路径（`same_policy_flow`） | 约定可比字段命中 / 总字段 | 约定字段差异数 | 首个偏离（`first_divergence`） | 弹窗文案与渲染面板 RGBA SHA-256（原版 vs 复原） | 本轮原始观测摘要（`raw_observations`，原版 vs 复原） |
|---|---|---:|---:|---|---|---|
| `level7_auto_restart` | `save_init="level_6"`，`level_7`（`turn_limit=1`）交 `sqrt(x)` → 自动退回 → 重开 `level_7` | `176 / 177` | `1` | `endgame_popup.slots[0].skin`：原版 `res://skins/target.svg` vs 复原 `res://assets/skins/target.ctex` | `YOU lOST` / `Team 2 Victory!`，`TimerLabel` `["  1  ","  0  "]`，`OffsetLabel` 归一标记 `NaN`；双方面板裁剪 `[495,247,932,667]` 逐位一致 `ed79d783fbf35bbade6898965eb14af2c6a4048c9b7dba7a048d9244a398d5ca` | `exprs=['sqrt(x)']` 同式、出生点随机不同；`raw_offset_label=" + NaN "`；自动退回 `ms_from_submit` `7277 ms` / `7247 ms`（`ms_to_campaign` `5024 / 5025 ms`）；`save_after="level_6"`、`level_8` 仍隐；重开保留旧式且只读 |
| `level7_exit_restart` | `save_init="level_6"`，`level_7` 按实时坐标交远离目标的 `±20*x` → 手点 `exit_play` → 重开 `level_7` | `176 / 177` | `1` | `endgame_popup.slots[0].skin`：原版 `res://skins/target.svg` vs 复原 `res://assets/skins/target.ctex` | `YOU lOST` / `Team 2 Victory!`，`TimerLabel` `["  1  ","  0  "]`，`OffsetLabel` 归一为有限值格式标记；双方裁剪逐位一致 `ed79d783fbf35bbade6898965eb14af2c6a4048c9b7dba7a048d9244a398d5ca` | 原始提交 `['-20*x']` vs `['-20*x']`，`raw_offset_label` `' - 278.585 '` vs `' - 349.806 '`；手动退出 `ms_from_submit` `2619 ms` / `2910 ms`（`frames_to_campaign=2`、`ms_to_campaign` `35 / 26 ms`）；`save_after="level_6"`、重开状态一致 |
| `level1_multiturn_auto` | `save_init="level_0"`，`level_1`（`turn_limit=5`）连交 5 发 `sqrt(x)` → 自动退回 → 重开 `level_1` | `176 / 177` | `1` | `endgame_popup.slots[0].skin`：原版 `res://skins/target.svg` vs 复原 `res://assets/skins/target.ctex` | `YOU lOST` / `Team 2 Victory!`，`TimerLabel` `["  5  ","  4  ","  3  ","  2  ","  1  ","  0  "]`；双方裁剪逐位一致 `ed79d783fbf35bbade6898965eb14af2c6a4048c9b7dba7a048d9244a398d5ca` | 5 发 `sqrt(x)`、`raw_offset_label=" + NaN "`、出生点随机不同；自动退回 `ms_from_submit` `7229 ms` / `7214 ms`（`ms_to_campaign` `5026 / 4997 ms`）；`save_after="level_0"`、`level_2` 仍隐；重开清空且可编辑 |
| `level0_hit_win_auto_restart` | 无初始存档，`level_0`（无限回合）按各自实时单位坐标交精确命中式 `%.7f*x` → 击中胜出 → 自动退回 → 重开 `level_0` | `174 / 177` | `3` | `endgame_popup.slots[0].face`：原版 `res://faces/regular_eyes.svg` vs 复原 `res://assets/faces/regular_eyes.ctex` | `YOU WON` / `Team 1 Victory!`，`TimerLabel` `["     ","     "]`；双方裁剪 `[495,247,932,667]` 逐位一致 `1014e2db5be659f8264c5d04e1fd3f4c3f15a1a9119b6b6a914f58a161ffd9d2`（6,461 黄 / 2,767 白 / 144,703 绿底采样） | 原始提交 `['0.2456466*x']` vs `['0.2653082*x']`，`raw_offset_label` `' - 2.308 '` vs `' - 5.662 '`；弹窗期间 `save_during_popup=null`；自动退回 `ms_from_submit` `8940 ms` / `8976 ms`（`ms_to_campaign` `5019 / 5026 ms`）后 `save_after="level_0"`、`level_1` 解锁 |

### 147.2 诚实偏离分析与 Wave H/I 修复闭环

四组流程试点中，`boot`、`campaign_open`、`level_start`、`play_turns`、`endgame_popup` 的标签/按钮/矩形/存档时机/2–10 号槽、`render_popup` 面板像素哈希与采样计数、`return_timing`、`after_return` 与 `restart` 的约定可比字段全部逐项一致；历史暴露与当前残留差异清晰分为两类：

1. **已修复的真实运行时场景树行为偏离（Wave G 发现、Wave H `eb4b4180` 闭合，Wave I `a02b5f0a` 进一步收口缺外观玩家回归：场景 1–3 原 4 项 → 现 0 项）**：
   - **历史现象（Wave G）**：打靶关由 Team 2（靶标实体）获胜进入 `EndGamePopUp` 实体兜底路径时，原版 `0x3da130 → 0x3dadf3 → 0x3db3e0`（〔观测〕：`0x3dab92..0x3dac44` 按占用桶扫描获胜玩家，无获胜玩家时经 `0x3dad4c → 0x3c66a0` 按桶扫描位置实体；注：此前笔误 `0x3d9910` 实落在 `0x3d9590..0x3d9b4c` 的 `append_function_entry`）仅给 `VictoryPlayerContainer1/SkinIcon` 绑定靶标贴图，**`FaceIcon.texture` 与 `HatIcon.texture` 保持 `null`**（`face=null, face_loaded=false, hat=null, hat_loaded=false`）；Wave G 复原玩家版曾误绑定 `res://assets/faces/no_face.ctex` 与 `res://assets/hats/no_hat.ctex`（`face_loaded=true, hat_loaded=true`），使场景 1–3 记录为 `172/177`（5 项差异）。
   - **修复与复测结果（Wave H/I/J）**：`src/graphwar_game_client.rs:1659-1666` 停止对 `is_target == true` 人工补入 `"no_face"` / `"no_hat"`（改为 `unwrap_or_default()`），`GraphwarRootNode`（`src/graphwar_root_node.rs:3030-3033`）已切换至 `LivePlayScreenControl`（`src/graphwar_play_screen_control.rs:1724,2186`）直接按 `GraphwarGraphicsManager` 绑定贴图，Wave I 移除了玩家缺失图形事件时向士兵借图的代码（见 [§149](#149-wave-i-复查缺陷闭环与固定输入双端对拍)），Wave J 进一步移除了结算候选上的人工排序（见 [§150](#150-wave-j-合并预检双端库绑定合同与结算候选原序闭环)）。Wave J 实机复跑确认场景 1–3 保持 **`176 / 177`**、场景 4 保持 **`174 / 177`**，约定可比流程字段中的**真实运行时场景树行为偏离为 0**，渲染面板 RGBA 哈希维持逐位一致。
2. **Wave J 留下的贴图路径差异**。当时未比较资源实例，后续裁决见[验证 §190](#190-贴图路径与缓存对象)。
   - **现象**：已加载的皮肤/脸/帽贴图在原版 `.pck` 中 `resource_path` 为 `res://{skins,faces,hats}/<name>.svg`，在复原客户端临时挂载目录中为 `res://assets/{skins,faces,hats}/<name>.ctex`（场景 1–3 仅 `slots[0].skin` 1 项，场景 4 为 `slots[0].{face,hat,skin}` 3 项）。
   - **原因**：复原仓库不提交版权 `.svg` 源码，由 `re/tools/extract_assets.py` 从正版 `.pck` 提取 `.ctex` 至 `assets/` 加载；与之对照，`EndGamePopUp` 的 `ClipButton` / `LongPressButton` 按钮图标因 `client/return.svg.import` 重映射，双方 `icon` 路径已完全一致（`res://return.svg`）。

### 147.3 覆盖边界与可复跑命令

本试点覆盖离线本地单人战役在随机出生点下的同操作策略流程（回合耗尽失败、手动退出、多回合倒计时与命中通关解锁/存档/重开），**不证明**随机战役两端初始坐标/提交斜率/原始偏移量/绝对耗时逐项相等，亦**不替代**固定初态/固定公式对拍（[dual_end_room_truth.py](../tools/dual_end_room_truth.py)）、`GameSetup` 多人行/聊天验证或 Broker HTTP 真实传输层测试。复跑以下两条命令须处于仅含 `lo` 的回环命名空间内（非回环网卡直接退出码 `1`），默认增量构建并校核 `player-build` 导出后实时拉起两端，对照 [dual_end_pilot_truth.jsonl](../fixtures/dual_end_pilot_truth.jsonl) 校验全部确定性字段与已登记偏离（默认校验 `orig_so_sha256`、`pck_sha256`、`artifact_identity` 导出与平台、约定可比字段及 `divergences`/`first_divergence`；复验已登记二进制时加 `--strict-rebuilt-sha --rebuilt-so <path>` 要求 `rebuilt_so_sha256` 逐字节一致）：

```bash
unshare --user --map-root-user --net bash -ec 'ip link set lo up; .reference/venv/bin/python re/tools/dual_end_pilot.py --check'
unshare --user --map-root-user --net bash -ec 'ip link set lo up; .reference/venv/bin/python re/tools/dual_end_pilot.py --check --strict-rebuilt-sha --rebuilt-so .reference/cargo-home/target/release/libgw2_rebuild.so'
```

## 148. Wave H Root 单写者切换、战场地绘类 `+8 B` 清理与布局总表

〔观测〕Wave H 在双独立分支完成并集成两项运行时结构收敛（`eb4b4180` + `dd8d0d45`），全部经 Linux x86-64（`.reference/game/libgraphwarrust.so`）与 Android arm64 2.0.60（`.reference/steam/android-2.0.60/libgraphwarrust.so`）反汇编、Rust 布局真值单测、Headless Godot 4.7.2 全量检查及 [§147](#147-wave-g-group-e-同操作策略双端流程试点验证原版-2060-vs-复原玩家版) 实机双端对拍交叉核验：

### 148.1 `GraphwarRootNode` 切换至 Contract 1/2 与诚实尺寸拆解

- **Contract 1（`GraphwarSetupControl`，release 精确 `512 B` / `0 B` 差）**：核对原版 Android `0x395550` / `0x3a6d48` 与 Linux `0x3ad220` 确认 `GraphwarRootNode` 本身**不持有 `setup_control` 字段**，而是经 `GraphwarNodes::get_node_by_name` 动态解析场景节点。本轮从 `GraphwarRootNode` 移除 `setup_control: Option<Rc<RefCell<LiveSetupControl>>>` 字段（省 8 B），彻底删除遗留 `LiveSetupControl` 桥接层（`src/graphwar_setup_control.rs`），所有 Root 与诊断路径直接操作 `Gd<GraphwarSetupControl>` 且在 Godot FFI 前释放 `texture_loader` 借用。
- **Contract 2（`LivePlayScreenControl`，release 精确 `144 B` / `RcBox 168 B` / `0 B` 差）**：将 `GraphwarRootNode.play_screen_control` 从 `Option<Rc<RefCell<GodotPlayScreenHost>>>`（`312 B` / `RcBox 336 B`）切换为 `Option<Rc<RefCell<LivePlayScreenControl>>>`（`144 B` / `RcBox 168 B`，与原版 Linux `0x522087` / arm64 `0x418334` 分配 `0xa8` 一致），删除遗留 `GodotPlayScreenHost` 与 `PlayScreenButtonTextures`（`src/graphwar_play_screen_control.rs`），并将帧同步与结算弹窗（含靶标无脸/帽兜底修复）统一收敛至单一路径。
- **`GraphwarRootNode` 与 `GraphwarVideoWriter` 三维度诚实布局拆解（零假填充、`default == player-build`、零 `player-build` 条件字段）**：不以总长断言暗示 `GraphwarRootNode` 或 `video_writer` 整块内存逐字节等价，严格区分三项独立维度：
  1. **字段自身尺寸**：`size_of::<GraphwarVideoWriter>() == size_of::<Option<GraphwarVideoWriter>>() == 0x1500`（`5,376 B`，对齐 `8`，启用 `video-codecs` 时在 [gdext_ui_layout_truth.rs](../tests/gdext_ui_layout_truth.rs) 直接断言，niche 优化与原版写入器占用一致）；
  2. **字段内已核对布局**：[§94.2](#942-写入器字段与引用计数) 的内部字段偏移（`stream +0x0`、`yuv +0x18`、`encoder +0x40`、`duration +0x14d0`、`timestamp +0x14e0`、`width +0x14e8`、`height +0x14ec`、`frame_width +0x14f0`、`frame_height +0x14f4`、`summary +0x14f8`）与原版一致（Linux x86-64 release `offset_of!` 实测复核）；
  3. **`GraphwarRootNode` 内部偏移与总尺寸（Wave H → K → L 渐进收敛至 Wave M 精确 `0 B` 差）**：原版 Linux 2.0.60 release 总长 `0x1708`（`5,896 B`；Linux `0x4116b2` / arm64 `0x38ce50` 分配 `GdCell 0x1738 - 0x30`），其中 `Option<GraphwarVideoWriter>` 位于 **`+0x00c8..+0x15c8`**，其余 34 项非视频字段占 `0x208`（`520 B`，`+0x0000..+0x00c8` 200 B 与 `+0x15c8..+0x1708` 320 B）。历次收敛轨迹完整保留如下：
     - **Wave H 基线**：`video-codecs` ON 总长 `0x19a8`（`6,568 B`，debug `0x19c8` / `6,600 B`，`video_writer` `+0x0390`，较原版 `+0x02c8` / `+712 B`），`video-codecs` OFF（`player-build`）总长 `0x04a8`（`1,192 B`，debug `0x04c8` / `1,224 B`，非视频净差 `+672 B`）；
     - **Wave K（[§151](#151-wave-k-livegameclient-观测剥离与真实服务端跨端物理房间对拍)）**：剥离 `LiveGameClient` 11 项观测字段与 2 项死布尔（`640 B -> 336 B`），收敛至 `video-codecs` ON `0x1878`（`6,264 B`，debug `0x1898` / `6,296 B`，`video_writer` `+0x0260`）与 OFF `0x0378`（`888 B`，debug `0x0398` / `920 B`，非视频净差 `+368 B`）；
     - **Wave L（[§152](#152-wave-l-root-瘦身攻略闭环隔离收口与本地自审引擎)）**：L1–L3 将 `LiveGameClient` 进一步瘦身至 `64 B`（`18 -> 9` 字段），收敛至 `video-codecs` ON `0x1768`（`5,992 B`，debug `0x1788` / `6,024 B`，`video_writer` `+0x0110`，偏移 `+0x0048` / `+72 B`）与 OFF `0x0268`（`616 B`，debug `0x0288` / `648 B`，非视频净差 `+96 B`）；
     - **Wave M（[§153](#153-wave-m-graphwarrootnode-35-字段最终收敛与直连-backend-会话架构)）**：彻底拆解 `GraphwarRootNode.live_client`（改由 `self.backend` 直驱全部会话）、将 `replay_screen_control` 装箱为 `Option<Rc<RefCell<LiveReplayScreenControl>>>`、移除非原版 `button_tx`/`replay_path_rx`/`built`、展平 `control_state` 并补全原版 `function_input`/`iap_holder` 后，64 位 release 构建最终收敛至：**`video-codecs` ON 总长精确 `0x1708`（`5,896 B`，`0 B` 差，debug `0x1738` / `5,944 B`），`video_writer` 位于 Root 内精确 `+0x00c8`（`+0x00c8..+0x15c8`，`0 B` 差）；`video-codecs` OFF（`player-build`）总长精确 `0x0208`（`520 B`，`0 B` 差，debug `0x0238` / `568 B`），不含该字段**。35/35 项原版字段偏移全部对齐（唯一例外是 `+0x15e0..+0x1620` 内一对对称 32 B 字段由 `repr(Rust)` 互换，详见 [§153](#153-wave-m-graphwarrootnode-35-字段最终收敛与直连-backend-会话架构)）。

### 148.2 三大绘制类移除 `+8 B` 缓存 `backend` 与 `EffectDrawer` 锚点勘误

- **原版动态查根模式（`观测`）**：Linux 与 arm64 反汇编确认 `EffectDrawer`、`EntityDrawer` 与 `GraphwarPlane` 的全部 9 个虚回调（`ready`/`process`/`draw`）均经 `GraphwarNodes::get_node_by_name::<GraphwarRootNode>`（Linux `0x3ab590` / arm64 `0x3a238c`）查 `"GraphwarRootNode"`，调用 `RawGd::bind`（Linux `0x4095a0` / arm64 `0x385d38`）克隆 `[root + 0x1668]` 处的 `Rc<RefCell<GraphwarBackend>>` 后立即释放 `GdRef`（`BorrowState::decrement_shared` GOT `0x9bb7c0` / `0x7ea3d4`），三个结构体均**无 `backend` 缓存字段**。
- **消除 `+8 B` 与 `EffectDrawer` 锚点勘误**：移除三者原有的 `backend: Option<Weak<RefCell<GraphwarBackend>>>`（各减 8 B）并在三个模块内加入编译期字段偏移与总长断言，使 `EffectDrawer`（`112 B` / `0x70`）、`EntityDrawer`（`272 B` / `0x110`）与 `GraphwarPlane`（`272 B` / `0x110`）全部达到 release **`0 B` 差**。同步修正 [gdext_drawers_layout_truth.rs](../tests/gdext_drawers_layout_truth.rs) 中原 Linux `EffectDrawer::destroy_storage` 过时锚点 `0x3a1228`（该地址调用 `0x3ba3e0`，属 `GraphwarLanVBox`）为实测锚点 **`0x3a1b08`**（`mov esi, 0xa0`，调用 `0x3b9900`；对应 arm64 `0x398e5c` `mov w1, #0xa0`，〔观测〕）。

### 148.3 全量 12/12 GDExtension 类、`LivePlayScreenControl` 与 22/22 Manager `0 B` 差汇总

Wave H 完成全部 11/11 非 Root GDExtension 类、`LivePlayScreenControl` 与 22/22 Manager 的 `0 B` 差对齐，Wave M 进一步完成 `GraphwarRootNode` 最终收敛；至此，**全部 12/12 个 GDExtension 类**、**`LivePlayScreenControl`** 与 **22/22 个 Manager** 在 64 位 release 构建（零假填充、零 `player-build` 条件结构字段）均达成相对原版 **`0 B` 差**：

| 分组 | 类集合与实测 release 尺寸（相对原版 `0 B` 差） | 真值单测 |
|---|---|---|
| 7 个绘制/控件类（`7/7`） | `GraphwarAdSwitch` `32 B`、`AxisDrawer` `32 B`、`GraphwarLongPressAnimation` `40 B`、`GraphwarButton` `152 B`、`EffectDrawer` `112 B`、`EntityDrawer` `272 B`、`GraphwarPlane` `272 B` | [gdext_drawers_layout_truth.rs](../tests/gdext_drawers_layout_truth.rs) |
| 4 个非 Root UI 类（`4/4`） | `GraphwarSetupControl` `512 B`、`GraphwarFunctionInput` `128 B`、`GraphwarLanVBox` `112 B`、`PlayerShowcase` `32 B` | [gdext_ui_layout_truth.rs](../tests/gdext_ui_layout_truth.rs) |
| Play 屏运行时控制体（`1/1`） | `LivePlayScreenControl` `144 B`（`RcBox<RefCell<...>>` `168 B`） | [gdext_ui_layout_truth.rs](../tests/gdext_ui_layout_truth.rs) / [play_screen_ownership_truth.rs](../tests/play_screen_ownership_truth.rs) |
| 核心 Manager（`22/22`） | 全部 22 个原版 `Graphwar*Manager` / `GraphwarGameRecorder` 等结构体逐项 `0 B` 差 | [manager_layout_truth.rs](../tests/manager_layout_truth.rs) |
| Root 节点（`1/1`，Wave M 精确 `0 B` 差） | `GraphwarRootNode`（Wave M）：`0x0208`（`520 B`，`video-codecs` OFF，`player-build` 无 `video_writer`）/ `0x1708`（`5,896 B`，`video-codecs` ON，`video_writer` 在精确 **`+0x00c8`**，`0 B` 差）vs 原版 `0x1708`（`5,896 B`，`video_writer` 在 `+0x00c8`；历次收敛：Wave H `0x04a8` / `0x19a8` / `+0x0390` / `+672 B` → Wave K `0x0378` / `0x1878` / `+0x0260` / `+368 B` → Wave L `0x0268` / `0x1768` / `+0x0110` / `+96 B` → **Wave M `0x0208` / `0x1708` / `+0x00c8` / `0 B`**） | [gdext_ui_layout_truth.rs](../tests/gdext_ui_layout_truth.rs) |

```bash
cargo test --release --offline -p gw2-re --no-default-features --features player-build --test gdext_ui_layout_truth --test gdext_drawers_layout_truth --test setup_control_ownership_truth --test play_screen_ownership_truth --test manager_layout_truth
cargo test --release --offline -p gw2-re --features gdext-bindings --test gdext_ui_layout_truth --test gdext_drawers_layout_truth
unshare --user --map-root-user --net bash -ec 'ip link set lo up; .reference/venv/bin/python re/tools/dual_end_pilot.py --check --strict-rebuilt-sha --rebuilt-so .reference/cargo-home/target/release/libgw2_rebuild.so'
```

## 149. Wave I 复查缺陷闭环与固定输入双端对拍

〔观测〕Wave I 针对 `e82be00d` 独立复查提出的四项问题（§1–§4）完成三组零重叠修复提交（`a55528d6`、`a02b5f0a`、`6b13ca7e`），并经实时回环双端验证、真实 Git 负对照与全量跨平台门禁闭合：

1. **结算栏缺失玩家外观不再借用士兵贴图（§1，`a02b5f0a`）**：移除 `src/graphwar_play_screen_control.rs`（`extract_backend_endgame_data`）中在 owner 缺失图形记录时把士兵 `(skin, face, hat)` 复制给玩家 ID 的逻辑，保留无获胜玩家时按位置 ID 取图的打靶关兜底路径；[play_screen_ownership_truth.rs](../tests/play_screen_ownership_truth.rs) 新增 3 例 live-room 外观回归测试。实机模拟 TCP 房间对拍（独立复查 `check_victory.py` 与永久工具 [dual_end_room_truth.py](../tools/dual_end_room_truth.py) Suite A）三组均 **`match True`**（`player`: `['blue', 'regular_eyes', 'soldier_helmet']`、`partial`: `['blue', None, None]`、`soldier`: `[None, None, None]`），同时 [§147](#147-wave-g-group-e-同操作策略双端流程试点验证原版-2060-vs-复原玩家版) 确认打靶关失败仍仅展示靶皮肤、胜利仍展示完整玩家贴图。
2. **`merge_agent.sh` 路径审阅与基线边界加固（§2，`a55528d6`）**：[merge_agent.sh](../tools/merge_agent.sh) 强制 `--base-sha` 为完整 40 位小写十六进制哈希（拒绝 `HEAD`/分支名/短哈希）；`--stage` 仅接受逐个字面文件路径（显式仓内合法文件符号链接按 `120000` 对象本身保留，拒绝目录、目录符号链接、经符号链接目录递归暂存与 Git pathspec 魔法）；内部路径枚举统一采用 `-z` NUL 分隔与 `core.quotePath=false` 支持非 ASCII 文件名；显式校验改名前后两端并保留已暂存删除；提交前对最终索引相对 `--base-sha` 的完整集合二次把关。[test_merge_agent.py](../tools/test_merge_agent.py)（Wave I 17 项、Wave J 扩充至 23 项真实 Git 测试，见 [§150](#150-wave-j-合并预检双端库绑定合同与结算候选原序闭环)）与复查 `check_merge.py` **7/7** 全通（`normal`/`delete`/`nonascii`/`rename` 退出码 `0`；`unlisted` 退出码 `5`；`directory` 与 `mutable_base` 退出码 `2` 且目录内未点名文件未被提交）。
3. **双端构建身份门禁、回环网络门禁与固定输入房间真值对拍（§3，`6b13ca7e`）**：
   - [dual_end_pilot.py](../tools/dual_end_pilot.py) 与新增永久工具 [dual_end_room_truth.py](../tools/dual_end_room_truth.py) 均默认按 `player-build` 增量构建、强制验证 ELF64 x86-64 `ET_DYN` 与 `nm -D --defined-only` 精确两项导出（`['__cxa_thread_atexit_impl', 'gdext_rust_init']`），并在启动前检查活跃网络命名空间仅含 `['lo']`。负对照实测传入同提交 `gdext-bindings` release 开发库（sha256 `55e9264d10b170d9dadb6b78d11aa3d8ea8ad22a3593931dc0411ea5d7aee768`，含 8 项 `gw2_*` 导出）时，两个工具均在加载 Godot 前拒绝并返回退出码 **`1`**。
   - [dual_end_room_truth.py](../tools/dual_end_room_truth.py) 在固定 `PosInfo` 坐标与固定回环 TCP 报文下执行 `verify_fixed_input_pair()`（要求 `identical_fixed_input=True`，任一初态坐标、提交文本或脚本帧不同即硬判失败），实测 **4/4 PASS**：Suite A（`player`/`partial`/`soldier`）全部 `match=True`，Suite B（`fixed_formula_0p5x`，双端固定提交 `"0.5*x"`）满足 `identical_fixed_input=True` 且 **`0` 差异**（双端 `OffsetLabel=' + 4.000 '`、`TimerLabel='  3  '->'  2  '`、`ViewFunctionsLabel='Alpha: f(x) = 0.5\u200b*\u200bx\n'`、`EndGamePopUp='Team 1 Victory!'` / `['blue', 'regular_eyes', 'soldier_helmet']`）。配套 [test_dual_end_pilot.py](../tools/test_dual_end_pilot.py) 17 项单元与负对照测试全绿。
   - 同步以 `player-build` 隔离客户端实跑 `check_room_rows.py`（原版与玩家版各 24 步 **`1,212/1,212`**）、[setup_room_live.py](../tools/setup_room_live.py)（21 帧/9 房名）、[input_room_live.py](../tools/input_room_live.py)（30 状态/28 请求/21 控件/6 步退出弹窗）与 [function_button_live.py](../tools/function_button_live.py)（1,238×3 按钮、774×2 按键、32 焦点、15×3 发射步、3 字体）全部一致。
4. **Root 与 `GraphwarVideoWriter` 三维度布局表述修正（§4，`a02b5f0a`）**：已同步修正 [§148.1](#1481-graphwarrootnode-切换至-contract-12-与诚实尺寸拆解) 与 [gdext_ui_layout_truth.rs](../tests/gdext_ui_layout_truth.rs)，明确拆分字段尺寸（`0x1500`）、字段内布局（[§94.2](#942-写入器字段与引用计数)）与 Root 节点内偏移（原版 `+0x00c8` vs 我方 release `video-codecs` ON `+0x0390`，`player-build` 为 `0x04a8` 无该字段）。

```bash
unshare --user --map-root-user --net bash -ec 'ip link set lo up; .reference/venv/bin/python re/tools/dual_end_room_truth.py --rebuilt-so .reference/cargo-home/target/release/libgw2_rebuild.so'
.reference/venv/bin/python re/tools/test_dual_end_pilot.py -v
.reference/venv/bin/python re/tools/test_merge_agent.py -v
```

## 150. Wave J 合并预检、双端库绑定合同与结算候选原序闭环

〔观测〕Wave J 针对 `cd5c1449` 独立复查提出的四项问题（§1–§4）与三处文档勘误（§3/§5）完成三组零重叠可独立回退提交（`172dfe55`、`662b64e1`、`8076d879`）及集成同步，全部经真实 Git 临时仓负对照、纯回环双端实机与全量台账门禁复核：

1. **合并预检 NUL 二进制解析、改名双端/复制区分与 `--title-match` 幂等（§3，`172dfe55`）**：
   - [merge_check.py](../tools/merge_check.py) 统一改用 `git diff -z` 原始字节流解析受保护路径、文件体积与二进制门禁，不再受 `core.quotePath=true` 转义引号、中文文件名或制表符干扰；重命名（`R*`）同时对旧路径与新路径独立执行保护判定，复制（`C*`）与重命名严格区分，不把未改动复制源误报为删除。
   - [doc06_insert.py](../tools/doc06_insert.py) 为 `--title-match` 增加源提交相对共同基线唯一新增正文的幂等判定：当且仅当目标文档已无冲突合入唯一同文一节时返回成功，缺失、重名异文、歧义或残留冲突标记均清晰中止；[merge_agent.sh](../tools/merge_agent.sh) 明确保留显式仓内合法文件符号链接（`120000` 对象本身），拒绝目录符号链接与经符号链接目录递归暂存，并在合并后任一校验失败时执行 `git merge --abort` 不遗留 `MERGE_HEAD`。
   - 配套 [test_merge_check.py](../tools/test_merge_check.py)（7 项）与 [test_merge_agent.py](../tools/test_merge_agent.py)（23 项）全绿；独立复查 `check_merge.py` **7/7** 与 `check_merge_more.py` **7/7** 全部命中预期（`clean-doc`/`title-merged` 均 `rc=0, committed=True, pending=False, sections=1`；`symlink` 按 `120000` 保留；`policy-ascii`/`policy-chinese`/`policy-chinese-literal`/`policy-move` 均在合并前 `rc=1, committed=False, pending=False` 拦截）。
2. **`--client` 实载库绑定核验、`ORIG_SO_SHA256` 排重与双向原始观测合同（§1/§4，`662b64e1`）**：
   - [dual_end_pilot.py](../tools/dual_end_pilot.py) 与 [dual_end_room_truth.py](../tools/dual_end_room_truth.py) 新增静态 `.gdextension` 映射解析与运行时双层探针（ClassDB 确认 `GraphwarRootNode` 存在且 `live_state_snapshot` 诊断接口缺席 + `/proc/self/maps` 逐进程核对实际映射的 `.so` 绝对路径与 SHA-256，打印 `runtime_maps_verified=True` 与 `actual_loaded_so_sha256`）；同时在复原侧显式拒绝已知原版 `ORIG_SO_SHA256`（避免 ABI 同导出误充复原产物），并将 `dual_end_room_truth.py` 的底层探针执行（`_run_probe`）与强制运行时校验包装（`_run_verified_probe`，供 Suite A/B 全路径调用）分离，兼顾既有外部探针兼容与 100% 运行时校验覆盖。
   - `verify_fixed_input_pair()` 强制校验实体坐标为有限数值（拒绝布尔/字符串伪坐标）、房间对象含完整 `entity_id/pos_x/pos_y/radius`、房间场景带非空 `scripted_frames`，需发射场景要求非空公式与真实出站更新/发射请求；`check_fixture()` 在剥离易变坐标与耗时前，对登记行与实测行双向执行结构、双层 SHA 与 `input_parity` 自洽检查（历史格式仅在显式 `--allow-legacy-fixture` 时放行）。
   - 配套 [test_dual_end_pilot.py](../tools/test_dual_end_pilot.py) **23/23** 全绿；独立复查 `check_client_binding.py` 实测 `pilot-dev`、`room-dev` 与篡改 `.gdextension` 映射的 `room-client` 全部 `rc=1` 拒绝且映射子进程计数 `{'libgw2_rebuild.so': 0, 'local_dev.so': 0}`；`check_observation_contract.py` 在 `--write` 前后均 9/9 负对照全拒、`identical`/`same` 正对照通过；[dual_end_room_truth.py](../tools/dual_end_room_truth.py) `--client` 与 `--rebuilt-so` 均 **4/4 PASS**（`runtime_maps_verified=True`）；[dual_end_pilot.py](../tools/dual_end_pilot.py) `--check --strict-rebuilt-sha` 实机通过（`rebuilt_so_sha256_exact=True`，库 sha256 `278ae5b330a124a2b8f060a05e8dc4db9f68b43de5641bc7af0d3706dff9ed00`）。
3. **结算栏候选顺序对齐原版管理器原序（§2，`8076d879`）**：
   - 〔观测〕Linux 原版 `0x3da130` 在 `0x3dab92..0x3dac44` 直接按 `HashMap` 占用桶扫描玩家键并经 `0x3dac83 / 0x3daca8 → 0x3db3e0` 填入获胜槽，无获胜玩家时在 `0x3dad4c → 0x3c66a0`（`0x3c6870 / 0x3c687e`）按桶扫描位置表，首个合格实体经 `0x3dadf3 → 0x3db3e0` 填入首槽后即退出。
   - Wave J 从 `src/graphwar_play_screen_control.rs`（`extract_backend_endgame_data`）移除 `players.sort_unstable()` 与 `get_all_positions_sorted()`，改为直接沿用本进程 `GraphwarPlayerManager::get_all_players()` 与 `GraphwarPlanePosManager::get_all_positions()` 的活表迭代原序，不动其余快照路径，也不人为随机打乱。
   - [play_screen_ownership_truth.rs](../tests/play_screen_ownership_truth.rs) 新增基于同一管理器实例迭代原序与固定非升序假宿主的多候选/多靶标回归单测；永久工具 [multi_candidate_victory_check.py](../tools/multi_candidate_victory_check.py) 双端实机 **2/2 套件 × 4 轮 PASS**（`multi_winner` 4 槽连续、成员集合 `{70,76,78,84}` 与独立贴图精确匹配、`unique_orders=(4,4)`、`sorted_count=(0,0)`；`target_fallback` 单槽兜底、脸/帽为 `null`、`counts_original={74:2,87:2}`、`counts_rebuilt={74:1,80:2,87:1}`）；独立复查 `check_victory.py` **3/3 `match True`**、`check_multi_victory.py`（6 轮：`unique_orders 6 5, sorted_count 0 0`）与 `check_target_choice.py`（6 轮：`original {74:4,80:1,87:1}`、`rebuilt {74:2,87:2,80:2}`）全部按预期通过，同时 `check_room_rows.py`（24 步 `1,212/1,212`）、[setup_room_live.py](../tools/setup_room_live.py)、[input_room_live.py](../tools/input_room_live.py) 与 [function_button_live.py](../tools/function_button_live.py) 均零回归。〔未知〕未独立复跑 Windows、macOS 与移动端；跨进程两张独立 `HashMap` 各自遵循本进程随机状态，不断言跨进程逐轮同序。

```bash
unshare --user --map-root-user --net bash -ec 'ip link set lo up; .reference/venv/bin/python re/tools/multi_candidate_victory_check.py'
unshare --user --map-root-user --net bash -ec 'ip link set lo up; .reference/venv/bin/python re/tools/dual_end_room_truth.py --rebuilt-so .reference/cargo-home/target/release/libgw2_rebuild.so'
.reference/venv/bin/python re/tools/test_merge_check.py -v
.reference/venv/bin/python re/tools/test_merge_agent.py -v
.reference/venv/bin/python re/tools/test_dual_end_pilot.py -v
```

## 151. Wave K `LiveGameClient` 观测剥离与真实服务端跨端物理房间对拍

〔观测〕Wave K 在双独立无重叠轨道完成两项结构与端到端验证收敛（`4b09f924`、`6e0f36a4`），全部经独立源码归档布局/引用测量、双配置 Rust 生命周期单测、回环真实服务端跨端互操作对拍及全量跨平台/三轴回放门禁核验：

1. **`LiveGameClient` 31 字段审计、11 项纯观测旁路剥离与 5 场景生命周期单测（`4b09f924`）**：
   - **纯观测字段外移至 `re/scaffold`**：将 `src/graphwar_game_client.rs` 中仅用于开发态快照/回归诊断的 11 项纯观测字段（共 `304 B`）迁出至新建旁路模块 [live_client_diagnostics.rs](../scaffold/live_client_diagnostics.rs)（`LiveClientDiagnostics`，经 `#[cfg(not(feature = "player-build"))]` 在 `re/scaffold/mod.rs` 挂载，线程局部 `LIVE_CLIENT_DIAG` 以 `Rc::as_ptr(&self.received) as usize` 为键，析构由 `Drop` 中 `try_with`/`try_borrow_mut` 无泄漏清理，回放倒带 `reset_for_replay_rewind()` 精确清空 7 项单发/障碍/特效字段并保留帧与事件计数），并删除 2 项无读者的死布尔字段（`setup_state_dirty`、`winner_saved_once`；同步移除 `src/graphwar_root_node.rs` 对应单行死写）。
   - **零 `#[cfg]` 结构字段与 `default == player-build` 严格一致**：`LiveGameClient` 保留 18 项真实会话/运行期字段（零 `#[cfg]` 字段、零假填充；`player-build` 置 `receive_probe = None` 且跳过全部观测写入），64 位 release 布局在 `player-build` 与 `gdext-bindings` 间逐偏移一致：
     * `LiveGameClient` 字段数 **`31 -> 18`**（`-13`），尺寸 **`640 B -> 336 B`**（`0x280 -> 0x150`，`-304 B`，内联净和 `334 B` + `2 B` 尾部对齐），编译器直接引用点 **`148 / 159 -> 99 / 104`**（`player-build` / `gdext-bindings`，`-49 / -55`）；
     * `GraphwarRootNode`（`live_client` 保持 `+0x58`）同步收缩 `-304 B`：`video-codecs` OFF（`player-build`）**`1,192 B -> 888 B`**（`0x04a8 -> 0x0378`，相对原版 `520 B` 非视频段净差 `+672 -> +368 B`），`video-codecs` ON（`gdext-bindings` release）**`6,568 B -> 6,264 B`**（`0x19a8 -> 0x1878`，`video_writer` 偏移 `+0x0390 -> +0x0260`，debug `920 B` / `6,296 B`），已同步固化于 [gdext_ui_layout_truth.rs](../tests/gdext_ui_layout_truth.rs) 与 [§148.1](#1481-graphwarrootnode-切换至-contract-12-与诚实尺寸拆解)；
     * `check_player_build_isolation.py --check` 确认 `player-build` 仅导出精确 2 项符号（`['__cxa_thread_atexit_impl', 'gdext_rust_init']`，0 项 `gw2_*`）且 `libgw2_rebuild.d` 零引入 `live_client_diagnostics.rs`（`scaffold` 依赖数 `35`）。
   - 现行复跑使用 `gw2-rebuild --lib`，在同 crate 中核对六项会话生命周期及两项请求回执。正式玩家库不挂载这组测试和 `live_runtime`。本节历史读数按当时构建保留。
   - **5 场景生命周期与资源归属真值套件**：新增 [live_client_lifecycle_truth.rs](../scaffold/unit_tests/live_client_lifecycle_truth.rs)，在 `default` 与 `--no-default-features --features player-build` 双配置下均全量运行并 **5/5 PASS**：战役开局/结算无重复写档（`campaign_lifecycle_and_no_duplicate_save`）、建房/入房跨房无队列泄漏（`create_join_and_no_cross_room_queue_leakage`）、断线重连重订不残留旧态（`reconnect_rejoin_resubscribe_clean`）、退房释放管理器与 Bot（`leave_cleanup_releases_managers_and_bots`）、回放启动/倒带重订且绝不写战役档（`replay_start_rewind_resubscribe_and_no_campaign_save`）。
2. **真实服务端跨端互操作物理/回合/死亡验证（`6e0f36a4`）**：
   - 新增永久工具 [dual_end_physics_room.py](../tools/dual_end_physics_room.py)、协议旁路与求解模块 [dual_end_physics_wire.py](../tools/dual_end_physics_wire.py) 与单元测试 [test_dual_end_physics_room.py](../tools/test_dual_end_physics_room.py)（**24/24 PASS**，三文件均 `< 56 KB`，满足 `merge_check.py` `≤ 100 KB` 门禁），专门填补 [dual_end_room_truth.py](../tools/dual_end_room_truth.py) 脚本化假服务端帧回放之外的真实物理计算验证空白。
   - 沿用 Wave J 全部安全与绑定门禁（仅 `lo` 回环网络、原版资产 SHA-256、`player-build` ELF64 与精确两项导出、拒绝 `ORIG_SO_SHA256` 与开发库、每进程 ClassDB + `/proc/self/maps` 运行时实载核验 `runtime_maps_verified=True`），通过严格被动透明回环 TCP 窃听代理（`LoopbackWireTap`，`injected_bytes=0, modified_bytes=0, parse_errors=[]`）双向实跑真实联机房间，**零脚本注入轨迹、回合或死亡事件**，并在 JSON 报告中显式标注 **`computation_source = "real_server_wire"`** 与跨局随机出生诚实区分 **`cross_run_comparison.spawn_parity = "per_room_random_spawns"`**（同房间 Host 与 Peer 接收同一真实服务端流故满足 `identical_fixed_input=True`，跨两局独立建房由 `GraphwarLevelGenerator` 随机生成障碍与出生坐标，不伪称跨局同初态）。
   - Wave K 集成实机验证（复原玩家库 sha256 `a6606e2fadfb9dc640830f191e6c76571238ee51850534d854d16964f8b6b034`，`runtime_maps_verified=True`，`probes=2`）**2/2 PASS**，两方向均达成 Host vs Peer **`0` 差异**与 `Line2D` 逐位一致：
     * **`orig_server_rebuilt_peer`（原版 2.0.60 服务端 ↔ 复原玩家版对端）**：透明旁路转发 `c2s=24`（`924 B`）/ `s2c=146`（`8,828 B`），`injected_bytes=0, modified_bytes=0`；初态单位 `231 (-8.5997, 4.9228, r=0.5)` 与 `234 (11.9558, -10.6067, r=0.5)`；实测真实回合切换 `[(233, 234, Team2, seq=75), (229, 231, Team1, seq=141)]`；第 1 回合偏靶 `20*x`（服务端修正 `20*x + 228.510`，`pts=2,732`，Host==Peer `Line2D` SHA `f16000410cda4ccf...`，`OffsetLabel=' + 228.510 '`）→ 第 2 回合直击 `-0.755492*x`（服务端修正 `-0.755492*x - 1.574`，`pts=3,517`，Host==Peer `Line2D` SHA `c40161b4e7a0203c...`，`OffsetLabel=' - 1.574 '`）→ 真实服务端下发 `entity_id=234` 死亡（`queued_tick=555`、`DeathEffect` `start_tick=555`、`LifeInfo(alive=False)` `seq=164`）→ 双方 `EndGamePopUp`（`Team 1 Victory!`，`YOU WON`/`YOU lOST`，slot 1 `['yellow', 'regular_eyes', 'soldier_helmet']`）**`0` 差异**。
     * **`rebuilt_server_orig_peer`（复原玩家版服务端 ↔ 原版 2.0.60 对端）**：透明旁路转发 `c2s=23`（`955 B`）/ `s2c=151`（`9,426 B`），`injected_bytes=0, modified_bytes=0`；初态单位 `230 (-12.8142, 13.0055, r=0.5)` 与 `235 (1.1121, 6.5843, r=0.5)`；实测真实回合切换 `[(229, 230, Team1, seq=81), (233, 235, Team2, seq=139)]`；第 1 回合偏靶 `20*x`（服务端修正 `20*x + 269.290`，`pts=213`，Host==Peer `Line2D` SHA `c73d0bb02398073b...`，`OffsetLabel=' + 269.290 '`）→ 第 2 回合直击 `0.461087*x`（服务端修正 `0.461087*x + 7.097`，`pts=2,086`，Host==Peer `Line2D` SHA `5875954350f2d61b...`，`OffsetLabel=' + 7.097 '`）→ 真实服务端下发 `entity_id=230` 死亡（`queued_tick=431`、`DeathEffect` `start_tick=431`、`LifeInfo(alive=False)` `seq=166`）→ 双方 `EndGamePopUp`（`Team 2 Victory!`，`YOU lOST`/`YOU WON`，slot 1 `['yellow', 'regular_eyes', 'soldier_helmet']`）**`0` 差异**。

```bash
cargo test --release --offline -p gw2-re --no-default-features --features player-build --test gdext_ui_layout_truth
cargo test --release --offline -p gw2-rebuild --lib --no-default-features --features player-build -- live_client_lifecycle_truth request_probe::tests
unshare --user --map-root-user --net bash -ec 'ip link set lo up; .reference/venv/bin/python re/tools/dual_end_physics_room.py --rebuilt-so .reference/cargo-home/target/release/libgw2_rebuild.so'
.reference/venv/bin/python re/tools/test_dual_end_physics_room.py -v
```

## 152. Wave L Root 瘦身、攻略闭环、隔离收口与本地自审引擎

〔观测〕Wave L 在四条零重叠独立轨道完成结构收敛、攻略欠账闭环、源码隔离/顺序校准与本地对抗自审基础设施（`90f904a1`、`425ce761`、`d13cfd76`、`20c64950`，合计 31 个文件零交叉），并完成全量派生台账与回环双端夹具同步：

1. **L1–L3 `LiveGameClient` 瘦身至 `64 B` 与 `GraphwarRootNode` 净差降至 `+96 B`（`90f904a1`）**：
   - **L1（4 项观测字段外移旁路）**：将 `ticks_processed`、`pending_effect_spawns`、`pending_chat_messages`、`dead_since_tick` 迁出 `LiveGameClient` 至 [live_client_diagnostics.rs](../scaffold/live_client_diagnostics.rs)（`#[cfg(not(feature = "player-build"))]`），同步移除 `src/graphwar_root_node.rs` 对应直接清理写操作。
   - **L2（删除 5 项死/冗余字段）**：删除 `replay_path`、`remote_addr`、`handshake_sent`、`local_connection_id` 与 `conn_handler`（连接状态与本地/回放路径统一归属底层后端与诊断旁路，不保留双份冗余字段）。
   - **L3（紧凑会话句柄与零 `#[cfg]` 字段）**：将 `mode: LiveClientMode` 精简为 `is_replay: bool`，将 `remote_host: ModuleContainerRemoteHost` 收缩为 **`16 B` `LiveRemoteHost`**（`event_queue: Rc<RefCell<GraphwarEventQueue>>` + `modules: Weak<RefCell<GraphwarModuleContainer>>`，2 字段、对齐 `8`）。`LiveGameClient` 最终保持 **9 字段、`64 B`（`0x40`、`Option<LiveGameClient> = 64 B`）**，在 `player-build` 与 `gdext-bindings` 间零 `#[cfg]` 字段且布局逐偏移一致（相对 Wave K `336 B` 再降 **`-272 B`**）。
   - **`GraphwarRootNode` 同步收缩 `-272 B`**：64 位 release 构建收敛为 **`video-codecs` OFF `0x0268`（`616 B`，debug `0x0288` / `648 B`）**、**`video-codecs` ON `0x1768`（`5,992 B`，debug `0x1788` / `6,024 B`，`video_writer` 偏移 `+0x0260 -> +0x0110`，较原版 `+0x00c8` 净偏 `+0x0048` / `+72 B`）**，非视频区段相对原版 `520 B` 净差由 `+368 B` 收敛至 **`+96 B`**，已固化于 [gdext_ui_layout_truth.rs](../tests/gdext_ui_layout_truth.rs)、[live_client_lifecycle_truth.rs](../scaffold/unit_tests/live_client_lifecycle_truth.rs) 与 [§148.1](#1481-graphwarrootnode-切换至-contract-12-与诚实尺寸拆解)。
2. **`re/docs/guide/` 全量 A 类闭环、C 类二进制收口与微分方程 AI 专节（`425ce761`）**：
   - [guide_debt.tsv](../fixtures/guide_debt.tsv)（226 行）中 **38/38 条 A 类欠账全部核验闭环**（`已核验闭环：就地升级`），同时 **37 条 C 类条目同步更新**（其中 **30 条全量升级**至 `[逐位]`/`[观测]`，**7 条部分闭合** 5/6 态仅保留网络同步耗时为 `[未知]`）；经 `python3 re/fixtures/guide_debt_recount.py --check` 逐章对账全通，[guide/README.md](guide/README.md) §3 的 9 章正文四档合计更新为：**`[逐位] 174`（`+23`）、`[观测] 358`（`+13`）、`[推断] 37`（`±0`）、`[未知] 23`（`-3`）**，共 1,668 行。
   - [guide/bot-行为说明.md](guide/bot-行为说明.md) 新增 **§5 微分方程模式 AI（`0x51d080`，`(1+λ)` 爬山搜索）**，逐项对照普通模式遗传搜索（`0x51b440`）与微分方程模式（`GraphwarModeManager +0x32 == 1`，`0x47a393` 唯一分派，每代 `s` 候选：`0` 号基函数 / `1..=20` 随机 `0x51df0c` / `21..=35` 变异 `0x51df79` / `36..s-1` 简化后变异、`V = source_len`、`0x51dcc6..0x51dd03` 顺序精评与 `25 s` 墙钟 `0x51d398`）。
   - [guide/04-AI与难度.md](guide/04-AI与难度.md) §4 与 [guide/bot-行为说明.md](guide/bot-行为说明.md) §2 补齐原版反汇编证据：距离项 **`tag 3`（`Miss`）** 经 `0x3c2bc0`（`0x3c3cea..0x3c4650`）遍历 `GraphwarPlanePosData` 全部存活非射手实体，并在 `0x51a750` 跳表 `0x1c63a0` 第 3 臂（`0x51acd1..0x51aee2`）查 `GraphwarTeamData` 仅保留异队或无队实体自 `1,000,000`（`0x51ab2d → 0x19fb30`）取 min；穿障计数 **`tag 4`（`0x8000000000000003`）** 仅在连续重复文本开启 `GraphwarShotCalculator[+0x3b]`（`0x4789e1..0x478a0b`）时由 `0x3c4c80..0x3c4f86` 统计并经第 4 臂（`0x51acc1..0x51acc8`）累加，在净命中为正且穿障点数非零时于 `0x51b063..0x51b075` 将有效命中封顶为 `1` 并于 `0x51b085..0x51b0a1` 扣除 `点数 × (步长 × 100)`。
3. **`player-build` 依赖隔离收口（`35 -> 24`）、`EntityDrawer` 定义序对齐与 16 项跨平台助手复审（`d13cfd76`）**：
   - 将 `re/scaffold/mod.rs` 中 11 个纯研究/探针/离线服务端模块（`history_probe`、`id_probe`、`obstacle_probe`、`offline_handshake`、`room_server_room_provider`、`server_broker_http_handler`、`server_broker_provider_connection` 等）及 `src/` 对应研究探针入口加挂 `#[cfg(not(feature = "player-build"))]`，[check_player_build_isolation.py](../tools/check_player_build_isolation.py) 门禁上限同步收紧为 `MAX_LINUX_SCAFFOLD_COUNT = 24`。本轮实测 release `player-build` `.so`（sha256 `58135c2d5465669af45be34c233153e850e743e6caff6754cb94c74b78b6c562`）`dep-info` 降至 **`63 -> 24`**（`-39` 项研究文件隔离，18 项必需运行期保持），精确导出 2 项（`['__cxa_thread_atexit_impl', 'gdext_rust_init']`，0 项 `gw2_*`）；[test_player_build_isolation.py](../tools/test_player_build_isolation.py) **10/10 PASS**。
   - `src/entity_drawer.rs` 调整 `impl INode2D for EntityDrawer` 与 `impl EntityDrawer` 块序，经 [file_structure.py](../tools/file_structure.py) 重建 [file_structure.tsv](../fixtures/file_structure.tsv) 确认 `EntityDrawer::{draw, ready}` 两项由 `顺序错` 转为 `顺序一致`，全仓 `顺序错` 由 **`5 -> 3`**（`顺序一致 137 -> 139`，合池 `相邻对一致 136/142 = 95.8%`，`全局 97.6%`；注：因 Rust 单一 `impl INode2D` 块同时包含 `ready`/`process`/`draw`，将整块后移使 `src/entity_drawer.rs` 单文件全局一致率由 `79%` 调为 `61%`，相邻对一致保持 `71% (5/7)`）。
   - [cross_platform_helpers.tsv](../fixtures/cross_platform_helpers.tsv)（共 24 行）完成全部 **16 项 `inferred-still-present-inlined`** 助手的 Linux / Android / Windows 2.0.60 三平台反汇编与反证核对（本节当时统计，后续校正见 §232。含 `5 historical-standalone`、`2 target-2.0.60-standalone`、`1 target-2.0.60-confirmed-inline`，`19 kept-wired` / `5 removed-historical-or-unused`），`check_evidence_ledgers.py --check` 实测 `0 discrepancies`（`c08=261, prose_locs=198, triage_248=248, entries=131, cross_platform_helpers=24`）。
4. **本地对抗式自审引擎 `self_audit.py` 与 17 项故障注入单测（`20c64950`）**：
   - 新增 [self_audit.py](../tools/self_audit.py) 与 [test_self_audit.py](../tools/test_self_audit.py)（**17/17 PASS**），把 Waves F–K 外部独立复查的全部 12 组检查（`merge`、`dual_end_unit`、`ledgers`、`docs`、`isolation`、`layout_archive`、`dual_end_live`、`negatives`、`cross_target`、`rust`、`godot`、`replays`）收编为一键可复跑本地自审工具。
   - 内建严格不吞错合同（任一正常步 `rc != 0` 或负对照步 `rc == 0` / 缺失预期拒绝标记均直接置 `overall_ok=False` 并以退出码 `1` 终止）、仓外 `git archive HEAD` 动态结构体字段解析与 `size_of`/`offset_of!` 双配置探测（禁止寄生 `player-build` 条件字段）、回环命名空间硬门禁（支持 `--auto-unshare`）与 `@@SELFTEST_COVERAGE missing=0` 防降级校验。
   - 同步完成 Wave L `dual_end_pilot.py --write` 回环实跑更新 [dual_end_pilot_truth.jsonl](../fixtures/dual_end_pilot_truth.jsonl)（sha256 `c69477b3f74914f55115ce5dc013e5365d4f6b08c9127c9b5035aa6233c05e59`，四场景维持 `176/177 × 3` 与 `174/177 × 1`、弹窗 RGBA 逐位一致、零运行时行为偏离），并同步重跑全部派生台账与 `struct_audit.py tsv/tsv2/tsv4 --check`（仅 `struct_audit2.tsv` 因 `src/graphwar_turn_manager.rs:39 -> 40` 1 行位移重算，零判定退步）。

```bash
.reference/venv/bin/python re/tools/self_audit.py --mode full --auto-unshare --base 1618ad3ff3392727667b0eb5f7391e2a20abf151 --rebuilt-so .reference/cargo-home/target/release/libgw2_rebuild.so --dev-so .reference/cargo-home/target/debug/libgw2_rebuild.so
.reference/venv/bin/python -m unittest discover -s re/tools -p 'test_*.py'
.reference/venv/bin/python re/tools/file_structure.py check --ours-so .reference/cargo-home/target/debug/libgw2_rebuild.so
.reference/venv/bin/python re/tools/struct_audit.py tsv --check
.reference/venv/bin/python re/tools/struct_audit.py tsv2 --check
.reference/venv/bin/python re/tools/struct_audit.py tsv4 --check
```

## 153. Wave M `GraphwarRootNode` 35 字段最终收敛与直连 `backend` 会话架构

〔观测〕Wave M（`77f40d3c`，自独立分支 `33f0db72` 拣选）依据 Linux 2.0.60 `0x3a22f0`（`init`）、`0x3ba4c0`（`drop`）、`0x3a2e10`（`ready`）与 Android 2.0.60 未 strip `0x395550`（`init`）、`0x39a6f0`（`ready`）反汇编对照，完成 `GraphwarRootNode` 全部 35 项原版字段的结构与会话架构收敛，使全部 **12/12 个 GDExtension 类 + `LivePlayScreenControl`（`144 B`）+ 22/22 个 Manager** 在 64 位 release 构建中均达成 **`0 B` 差**（零假填充、零 `player-build` 条件结构字段）：

1. **直连 `self.backend` 会话架构与 35 字段精准收口**：
   - **拆解 `GraphwarRootNode.live_client`（`-64 B`）**：移除 Root 节点上非原版封装字段 `live_client: Option<LiveGameClient>`，战役、本地建房、远程入房与回放四类会话全部直接经 `self.backend: Rc<RefCell<GraphwarBackend>>` 驱动（对齐原版 Linux `0x3a22f0` / `0x3ba4c0` / `0x3a5760`）；同时在 `src/graphwar_game_client.rs` 抽取共享 `pub(crate)` 接收/快照辅助逻辑，并原样保留独立的 `LiveGameClient`（9 字段、`64 B`）供独立生命周期回归套件复用。
   - **装箱 `replay_screen_control`（`-48 B`）**：原 `replay_screen.rs`（现已并入 [graphwar_replay_control.rs](../../src/graphwar_replay_control.rs)）中 `LiveReplayScreenControl::mount` 改为返回 `Rc<RefCell<Self>>`，Root 节点改为 `Option<Rc<RefCell<LiveReplayScreenControl>>>`（`8 B`），与原版 `+0x16b8..+0x16f0` 处全部 8 项控制器槽位（`button_manager`、`function_button_manager`、`play_screen_control`、`campaign_control`、`lobby_control`、`player_screen_control`、`replay_screen_control`、`audio_control`）逐槽对齐。
   - **移除非原版字段并迁移开发态诊断旁路**：删除 `button_tx`（`-16 B`）、`replay_path_rx`（`-16 B`）与 `built`（`-1 B`）；将开发/诊断期使用的 `replay_path_rx`、`request_player_on_connect`、接收探针/摘要、`LiveClientDiagnostics` 与合成 `IAP_holder` 节点统一迁入 [graphwar_root_node_diagnostics.rs](../scaffold/graphwar_root_node_diagnostics.rs) 的 `RootNodeDiagnostics` 旁路（含 `Drop` 自动清理，在 `player-build` 下零编译侵入）。
   - **展平 `control_state` 并补全 2 项原版 Godot 句柄**：将原 `control_state: RootControlState` 展平为原版 8 项内联字段（`selected_level`、`capture_countdown: Option<u32>`、`clear_media_message_at`、`video_end_tick: u32`、`is_saving_summary`、`waiting_for_permissions`、`app_mode`、`previous_game_state`，对齐 `0x3a2b30 mov dword [r15+0x1702], 0x8010000`），并补齐原版 2 项 Godot 节点句柄：`function_input: Option<Gd<GraphwarFunctionInput>>`（`+32 B`，`+0x0000`）与 `iap_holder: Option<Gd<Control>>`（`+24 B`，`+0x0040`）。
2. **35 字段实测布局与两处诚实技术注记**：
   - **尺寸与关键偏移完全对齐**：仓外归档探针（`self_audit.py --only layout_archive`）与 [gdext_ui_layout_truth.rs](../tests/gdext_ui_layout_truth.rs) 双配置实测确认：`GraphwarRootNode`（34 项无条件非视频字段 + 1 项 `#[cfg(feature = "video-codecs")] video_writer`）在 64 位 release 下 **`video-codecs` OFF（`player-build`）精确 `0x0208`（`520 B`，debug `0x0238` / `568 B`）**，**`video-codecs` ON（`gdext-bindings`）精确 `0x1708`（`5,896 B`，`0 B` 差，debug `0x1738` / `5,944 B`）**，且 **`offset_of!(GraphwarRootNode, video_writer) == +0x00c8`（精确 `0 B` 差）**。
   - **诚实注记 1（`+0x15e0/+0x1600` 对称 32 B 字段 `repr(Rust)` 互换）**：全部 35 项字段实测偏移中，33 项与原版 `0x3a22f0`/`0x3ba4c0` 逐字节一致；仅 `+0x15e0..+0x1620` 区间内一对等长 32 B 相邻字段因 `repr(Rust)` 排布表现为 `crash_report_address: Option<SocketAddr>` 在 `+0x15e0`、`broker_endpoint: Option<BrokerEndpoint>` 在 `+0x1600`（原版 `broker_address` 在 `+0x15e0`、`crash_report_address` 在 `+0x1600`），总跨度仍精确为 64 B 且 `+0x1620`（`base`）起后续偏移零漂移。
   - **诚实注记 2（`file_structure.tsv` 第 134 行 `0x3a5660` 等行号平手）**：重建 [file_structure.tsv](../fixtures/file_structure.tsv) 后全仓维持 `顺序一致=139`、`顺序错=3`（合池 `相邻对一致 136/142 = 95.8%`、`全局 97.6%`）；其中 `src/graphwar_root_node.rs` 第 134 行（`1338 GraphwarRootNode::ready`，`0x3a5660`，`W` 档，标 `顺序错`）实为 `GraphwarRootNode::ready::{{closure}}`，与第 131 行（`1302 GraphwarRootNode::ready`，`0x3a2e10`，`S` 档）共同映射至同一行号 `src/graphwar_root_node.rs:3869`。因 [file_structure.py](../tools/file_structure.py) 判定严格不等式 `prev_m["our_line"] < r["our_line"]`（`3869 < 3869` 恒为假），并非源码函数序颠倒；`src/graphwar_root_node.rs` 全部 `S` 档方法已按原版升序排列，未为此人为搅动源码。
3. **生命周期回归扩充（`6/6`）、隔离与全量派生台账同步**：
   - [live_client_lifecycle_truth.rs](../scaffold/unit_tests/live_client_lifecycle_truth.rs) 在保留既有 5 组 `LiveGameClient` 生命周期场景的同时，新增第 6 组 **`direct_backend_session_lifecycle_without_live_client_wrapper`**，在 `default` 与 `--no-default-features --features player-build` 双配置下全部 **6/6 PASS**，端到端覆盖不经 `LiveGameClient` 包装的 `GraphwarBackend` 战役、远程入房、回放启动/倒带与 `resubscribe_to_events` 闭环。
   - 同步以 Wave M release `player-build` 库（sha256 `5e218d53d4bd9a44df79cb4793d762cfdc1dd05e224921a45c8b30a7a1807f56`，`nm -D` 精确 2 项导出 `['__cxa_thread_atexit_impl', 'gdext_rust_init']`，`dep-info` 保持 `63 -> 24`）在纯回环命名空间（`net=['lo']`）完成 `dual_end_pilot.py --write` 更新 [dual_end_pilot_truth.jsonl](../fixtures/dual_end_pilot_truth.jsonl)（sha256 `f3e04094bce47da9ad2c10ab74808caa0c1b106e01565eb3d0020104907e183e`，四场景保持 `176/177 × 3` 与 `174/177 × 1`、弹窗 RGBA 逐位一致），并重跑全部派生台账（`struct_audit.py tsv/tsv2/tsv4 --check` 零位移全通）。

```bash
.reference/venv/bin/python re/tools/self_audit.py --mode full --auto-unshare --base 8a2922b29f97efd6398f08730e40b8fda3a462e5 --rebuilt-so .reference/cargo-home/target/release/libgw2_rebuild.so --dev-so .reference/cargo-home/target/debug/libgw2_rebuild.so
cargo test --release --offline -p gw2-re --no-default-features --features player-build --test gdext_ui_layout_truth
cargo test --release --offline -p gw2-rebuild --lib --no-default-features --features player-build -- live_client_lifecycle_truth request_probe::tests
.reference/venv/bin/python re/tools/file_structure.py check --ours-so .reference/cargo-home/target/debug/libgw2_rebuild.so
```

## 154. Wave N 控制器与后端零差布局、实机多维双端真值与全仓零告警收口

〔观测〕Wave N 在四条零文件重叠轨道（`5473e365`、`05e4e714`、`c1b77f47`、`b44644d6`）及本集成提交中完成核心控制器/后端全量零差布局收敛、`AppMode::Replay` `EndingGame` 原版门控修复、三大全新实机双端真值套件与全工作区零告警收口：

1. **`GraphwarBackend`（`608 B`）与全部 9 项非 GDExtension 控制器零差布局（`45/45` 核心对象 `0 B` 差）与 `player-build` 依赖再收口（`24 -> 19`）**：
   - **后端与控制器零字节差**：`GraphwarBackend` 去除死字段 `client_addr`（`-24 B`），在 64 位 Linux/Android release 下收敛至原版精确 **`608 B`**（`0x260`，Windows `616 B`，`RcBox = 0x278`，原版 Linux `0x3a2938` / Android `0x39a2f8`）；同步将 `GraphwarRootNode` 持有的其余 9 项非 GDExtension 控制器全部收敛至原版精确 `0 B` release 差：`LiveCampaignControl` **`16 B`**（`0x10`，`0x3a3e51`）、`LiveLobbyControl` **`96 B`**（`0x60`，`0x3ef990->0x523c37`）、`GraphwarPlayerScreenControl` **`32 B`**（`0x20`，`0x4f8799`，以离线安全可空 `RawNode` 替代 `Option<Gd<Node>>`）、`LiveReplayScreenControl` **`160 B`**（`0xa0`，`0x4c6b40->0x523427`，消除双重装箱与外包装，并在 `not(player-build)` 下为 `REPLAY_DIAG` 旁路补齐 `Drop` 即时清理）、`GodotAudioControl` **`216 B`**（`0xd8`，`0x4bf550->0x5238da`）、`GodotTextureLoader` **`672 B`**（`0x2a0`，`0x3a29ce`，当时的六个直接图标槽采用 `TextureHandle(RawTexture)`，后续见[§258](#258-贴图的键值与释放顺序)）、`ButtonManager<Gd<GraphwarButton>>` **`40 B`**（`0x28`，`0x3a374b`）、`FunctionButtonManager<Gd<GraphwarButton>, Gd<GraphwarFunctionInput>>` **`64 B`**（`0x40`，`0x3f02d4`）及 `GraphwarLogger` **`160 B`**（`0xa0`，`0x3a281a`）。至此 **12 项 GDExtension 类 + 10 项根节点非 GDExt 控制器（`LivePlayScreenControl` + 上述 9 项）+ `GraphwarBackend` + 22 项客户端管理器 = 45/45 核心运行期对象全部达到 `0 B` release 字节差**（另有 `GraphwarVideoWriter` `5,376 B`、3 项服务端/录制容器管理器与 9 项核心会话/引擎基础设施类型亦保持 `0 B` 差），均固化于 [non_gdext_controller_layout_truth.rs](../tests/non_gdext_controller_layout_truth.rs) 与 [manager_layout_truth.rs](../tests/manager_layout_truth.rs)。`LiveGameClient` 亦同步收缩为 **`48 B`**（7 字段，零 `#[cfg]` 字段，默认与 `player-build` 一致）。
   - **脚手架消解与 `player-build` 隔离收口**：删除 `re/scaffold/player_screen_host.rs` 与 `re/scaffold/replay_screen.rs`（逻辑并入对应原版模块 `src/graphwar_player_screen_control.rs` 与 `src/graphwar_replay_control.rs`），将 `windows_math.rs`（Linux `player-build` 改用内联 `f64` 封装与 `elf_math`）、`plane_events.rs` 与 `receive_probe.rs` 迁出 Linux `player-build` 编译单元；[check_player_build_isolation.py](../tools/check_player_build_isolation.py) 上限收紧至 `MAX_LINUX_SCAFFOLD_COUNT = 19`（`dep-info` 从 `63 -> 24 -> 19`），本轮 release `player-build` `.so`（sha256 `8537db72c148dc3bcc853225c9ff48c14bdd72cbfceb2d39e3481369a039918f`）`nm -D` 保持精确 2 项原版导出（`['__cxa_thread_atexit_impl', 'gdext_rust_init']`，`0` 项 `gw2_*`）。
2. **Linux 2.0.60 `0x3a6f50` `AppMode::Replay` `EndingGame` 弹窗抑制修复**：
   - 新建实机回放对拍工具 [dual_end_replay_truth.py](../tools/dual_end_replay_truth.py) 在首跑 CP 4（`tick=7246`，`EndingGame`）捕获真实行为差异：原版 Linux 2.0.60 在 `0x3a6f50..0x3a6f5e -> 0x3a8a09`（`movzbl 0x1704(%rbx),%eax; dec %al; cmp $0x2,%al; jae 0x3a8a09`）仅对 `AppMode::Campaign(1) | AppMode::Multiplayer(2)` 调用 `update_end_game_pop_up`（`0x3da130`）并弹出 `EndGamePopUp`，而在 `AppMode::Replay(4)` 下保持隐藏（`popup_visible=False`）。
   - `src/graphwar_root_node.rs` 的 `EndingGame` 分支已补齐 `matches!(state.app_mode, AppMode::Campaign | AppMode::Multiplayer)` 门控（同时保持 `previous_game_state` 无条件更新），并在 [root_foundation_truth.rs](../tests/root_foundation_truth.rs) 与 [live_client_lifecycle_truth.rs](../scaffold/unit_tests/live_client_lifecycle_truth.rs) 补入 5 态 `AppMode` 回归断言；修复后实机对拍 CP 4 两侧 `popup_visible=False`、`divergences=0`。
3. **三组新增实机双端真值套件（原版 Linux 2.0.60 vs 本轮 release `player-build` `.so`，均在 `net=['lo']` 回环隔离下实测通过）**：
   - **DiffEq RK4 双向真实服务端互操作**（[dual_end_diffeq_room.py](../tools/dual_end_diffeq_room.py) + [test_dual_end_diffeq_room.py](../tools/test_dual_end_diffeq_room.py) 25 项单测）：双向 **2/2 PASS**（`orig_server_rebuilt_peer` 与 `rebuilt_server_orig_peer` 均 `mode=DiffEqFunction(1)`、`injected=0, modified=0`、`YButton` 可见且启用、`dy/dx = ` 标签一致、`runtime_maps_verified=True`、`runtime_classdb_dev_diagnostics=False`），每轮含 `y` 非线性偏微分表达式（`0.2*y` 及带常项 `0.06000*y-...`）均通过直调原版 `.so` `0x3c2530` 的 `NativeOrigRk4Oracle` 实现 Host == Peer == 原版机器码三向 `Line2D` SHA-256 逐位一致。
   - **`.gwr` 回放 5 阶段全流程实机对拍**（[dual_end_replay_truth.py](../tools/dual_end_replay_truth.py) + [test_dual_end_replay_truth.py](../tools/test_dual_end_replay_truth.py) 11 项单测，含缺失 `Line2D` 时安全写 `--out-json` 无 `IndexError` 防护）：只读读取冻结语料 `1783012445`（`US Room 1`，sha256 `756b4f38a977787b03fd206c37bdd0ad094cc40ed1f6c93434667286c4663820`）并隔离种入临时 `HOME`，全 5 阶段 **`divergences=0, ok=True`**：`ReplayLobby`（`US Room 1` / `2026-07-02 17:14:05` + 4 模式图标）、CP 0、CP 1（`16,372/16,372` 点 `Line2D` SHA-256 `e0fdc6e3ecad9dd9...` 逐位一致 + `toggle_view_functions`）、1.6 s 暂停冻结（96 帧均 `01:58`）与恢复递增（`01:58 -> 01:57`）、CP 3（`6,808/6,808` 点 `Line2D` SHA-256 `181964a6337393fb...` 逐位一致）、CP 4 `EndingGame`（两侧 `popup_visible=False`）及 4 次 `⏮︎` 倒带回 CP 0。
   - **Bot AI 双向跨端互操作与玩家页/音频实机对拍**（[dual_end_bot_profile_truth.py](../tools/dual_end_bot_profile_truth.py) + [test_dual_end_bot_profile_truth.py](../tools/test_dual_end_bot_profile_truth.py) 15 项单测）：Suite A 双向 **2/2 PASS**（`bot_orig_server_rebuilt_peer` `HAL`/`bot_0` `1,333/1,333` 点、`bot_rebuilt_server_orig_peer` `Skynet`/`bot_0` `302/302` 点，均 `injected=0, modified=0`、Host/Peer `Line2D` SHA-256 逐位一致）；Suite B **PASS**（`DualTest42`/`blue`/`anime_eyes`/`crown` 写入的 `69 B` `user://player.config` 逐字节一致 sha256 `b3daf6dca95a6ea4f32d6a3dc93e8e310a111f209483a11743771d021bd8de5d`、`PlayerShowcase` 像素一致、`MuteButton` 总线静音与图标 `divergences=0`）。
4. **全工作区零告警、`self_audit` 拆分扩容与全量台账同步**：
   - 全工作区在默认、`--features gdext-bindings` 与 release `player-build` 矩阵下编译均 **0 告警**（含 `re/src/lib.rs` 消除 `unused_dependencies` 与 4 处 `#[cfg(all(test, not(feature = "player-build")))]` 收窄）。
   - 将实机双端运行器、Godot 无头套件与负对照拆分至 [self_audit_live.py](../tools/self_audit_live.py)（两文件分别为 `70.5 KB` / `26.6 KB`，均满足 `< 100 KB` Tier ① 预算），在 [self_audit.py](../tools/self_audit.py) 全量接入上述 3 项单测、3 项实机双端真值（附 JSON 契约校验）、9 项新增负对照及 `layout_archive` / `rust` 中的 `non_gdext_controller_layout_truth`（[test_self_audit.py](../tools/test_self_audit.py) **19/19 PASS**）。
   - 以本轮 release `player-build` `.so` 重录并核验 [dual_end_pilot_truth.jsonl](../fixtures/dual_end_pilot_truth.jsonl)（sha256 `cce3a895eae5b7ad4810e7beb39ca28884c72ca7c1cc2143a1a3e03f598a0926`，4/4 `rebuilt_so_sha256_exact=True`），同步重跑五份派生台账、[file_structure.tsv](../fixtures/file_structure.tsv)（`相邻对一致 136/142 = 95.8%`、`全局 97.6%`、`顺序一致=139`、`顺序错=3`）与 `struct_audit.py tsv/tsv2/tsv4 --check`（更新 `ReplayControl` 行号至 `:201`，三表全通）。

```bash
.reference/venv/bin/python re/tools/self_audit.py --mode full --auto-unshare --json-out .agent-work/waven_self_audit_full.json --md-out .agent-work/waven_self_audit_full.md
.reference/venv/bin/python re/tools/dual_end_diffeq_room.py --rebuilt-so .reference/cargo-home/target/release/libgw2_rebuild.so
.reference/venv/bin/python re/tools/dual_end_replay_truth.py --rebuilt-so .reference/cargo-home/target/release/libgw2_rebuild.so --display-num 92
.reference/venv/bin/python re/tools/dual_end_bot_profile_truth.py --rebuilt-so .reference/cargo-home/target/release/libgw2_rebuild.so --display-num 94
cargo test --release --offline -p gw2-re --no-default-features --features player-build --test non_gdext_controller_layout_truth --test manager_layout_truth
```

## 155. Wave N 后的整分支复核

〔观测〕分支起点 `670cee9f` 到 `9286b5b3` 共 64 次提交。§154 的全量测试沿用当时记录，其中合并检查默认只比较最后一次提交。以分叉点重跑时，6 份注释档案超过单文件 100 KiB 限额，且模块表的空尾列触发 `git diff --check`。按完整注释块分页后，逐块与 `9286b5b3` 对照，6 份档案的 2,303 块内容及次序均相同。模块表用 `-` 表示无附注。

〔观测〕核过三个受保护路径的变化。`client/src/audio/extract_audio.py` 跟随工具移到 `re/tools` 调整导入，`src/game.rs` 的离线驱动移到 `re/scaffold/offline_match.rs`，`src/lib.rs` 接回扩展注册入口。下列授权仅针对本次迁移，后续改动需重新审阅。

〔观测〕[战役校验器](../tools/dual_end_pilot.py) 现在分别检查基准和本次运行的装载记录。必须实际验证映射、拷贝、库路径、哈希与诊断接口状态。持久化时把暂存库路径记为 `res://libgw2_rebuild.so`。§154 所列文件指纹对应改写路径前的快照。这次路径改写保留了当时的四条战役观测和两端库哈希。后续根节点修复重新采样，见 §156。

〔未知〕§153、§154 的尺寸差为零只说明相应构建的对象大小一致。以根节点为例，§102.1 与 §153 中两个地址的偏移当时仍有出入。后续复核见 §156。对象总长不能证明字段类型、偏移、源码边界或未执行的行为分支。

在合入点复查时显式指定旧主分支起点，使用 [交接文档](HANDOVER.md) §2 的环境和冻结语料。

```bash
.reference/venv/bin/python re/tools/self_audit.py --mode full --auto-unshare \
  --base 670cee9fdfe4eacc649052221342cfc9e31d899f \
  --allow client/src/audio/extract_audio.py --allow src/game.rs --allow src/lib.rs
python3 re/tools/extract_annotations.py --check
.reference/venv/bin/python re/tools/root_init_oracle.py --check
```

## 156. 根节点地址字段与房间目录

〔观测〕合入点 `6b39c7bb` 从 `670cee9f` 快进 65 次提交。§155 的整分支检查 72 项通过，包含 24 个 Godot 检查脚本与 34 组自测。401 份回放的 SHA-256 均相符，282 份含发射。按 [三轴命令](HANDOVER.md) §2，`fire/default` 和 `batch/default` 各有 652/1080 个结算批内容相同、368/380 个延迟死亡集合相同。`batch_conv/batch/strict` 分别为 652/1080、348/380。三轴事件种类顺序均为 1080/1080，挖洞点均为 207/294。基线未变，内容仍有 428 批差异。

〔观测〕§153 留下的两个地址可由 Linux 2.0.60 的写入、读取和实参交叉识别。§102.1 的 [根节点初始化探针](../tools/root_init_oracle.py) 对照空值、IPv4、带作用域的 IPv6 及无效地址。`0x3a2b5d` 与 `0x3a2b88` 向两个槽首分别写入 16 位标签。

| 字段 | Linux 根节点 | 读取及去向 |
|---|---|---|
| `broker_address` | `+0x15e0` | `0x3b18df / 0x3b3134 / 0x3b3747 / 0x3b37f4 / 0x3b3911 / 0x3b3dfe` 各取连续 32 字节，经 GOT `0x9baa50` 调用 `0x515500`。后端已有处理器时不重复启动，见 §49。 |
| `crash_report_address` | `+0x1600` | `0x3a2e54..0x3a2e7e` 在 `ready` 中把后一个槽送入 `0x4c5fa0`。复原端继续保留地址，自动上传仍未启用，见 §60。 |

〔观测〕原来的 `Option<BrokerEndpoint>` 可持有目录 URL。Linux x86-64 上用 rustc 1.99.1 量得它与 `Option<SocketAddr>` 均为 32 字节，对齐分别为 8、4。根节点改为保存两份 `Option<SocketAddr>`，目录策略在启动处理器时选择。未添加占位字段或指定结构布局。复原端扩展选项的读取时机见 [客户端说明](16-client.md)。

| Linux x86-64 release | 根节点大小 | 视频写入器 | Broker / 报告地址 | 和原版的关系 |
|---|---:|---|---|---|
| `player-build`，关默认特性 | 520 B | 无 | `+0xe0 / +0x100` | 去除 `0x1500` 字节写入器后的预测位置 |
| `player-build,video-codecs` | 5,896 B | `+0xc8` | `+0x15e0 / +0x1600` | 以上偏移与原版相同 |
| `gdext-bindings`，开默认特性 | 5,896 B | `+0xc8` | `+0x15e0 / +0x1600` | 以上偏移与原版相同 |

[归档探针](../tools/self_audit.py) 针对有视频的两种构建检查 14 个根节点字段，无视频版检查其中 13 个。[后端测试](../tests/manager_layout_truth.rs) 分别检查 9 个偏移。依次是 `replay +0x0`、`server +0x60`、`function_text +0xe0`、`room_name +0xf8`、`lan_broadcaster +0x110`、`player_config +0x1d0`、`subscriptions +0x1d8`、`client +0x1e0` 与 `broker +0x228`，依据见 §102.1、§49 和 [网络章节](09-network.md)。〔未知〕其余字段的全部语义、原版声明顺序和各工具链的排布稳定性。

〔逐位〕[Battle 点击探针](../tools/broker_cli_probe.py) 在仅有回环的网络中，分别启动原版 Linux 客户端和已导入的复原玩家版。每个窗口核对进程实际映射的库路径、inode 和 SHA-256。8 组中，分开传值、等号、下划线别名和两种地址同时指定共 4 组，均发出相同的 `00 35` 和 Linux `VersionInfo`。缺省、分隔符前、重复参数和无效地址共 4 组，均向不转发的代理发出相同的首行 `CONNECT graphwar.com:443 HTTP/1.1`。两端使用各自的回环端口，逐位结论仅限捕获的报文。

〔观测〕[房间列表探针](../tools/broker_scene.py) 再使用同一版 Godot 加载两个库。直连的 10 帧列表变化、端口拒连与代理失败对得上。额外在复原端检查本地 HTTP 目录返回正确地址、错误地址和截断正文。未访问公开目录。战役仍按相同操作策略对照，随机布局和 `.svg` / `.ctex` 资源路径差异保留在 [原始记录](../fixtures/dual_end_pilot_truth.jsonl)。

```bash
PY=.reference/venv/bin/python
for oracle in root_args root_init broker_address broker_output broker_lifetime broker_events room_lookup; do
    "$PY" "re/tools/${oracle}_oracle.py" --check || exit 1
done
cargo build --release --offline -p gw2-rebuild --lib --no-default-features --features player-build
unshare --user --map-root-user --net bash -ec '
    ip link set lo up
    .reference/venv/bin/python re/tools/broker_cli_probe.py --check-rooms \
      --rebuilt-so "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
'
"$PY" re/tools/self_audit.py --only layout_archive
```

## 157. 文件内顺序检查的并列与交叠

〔观测〕[预先写定的判据](../fixtures/file_structure_plan.txt) 第 3.2 节要求相邻对两侧都能区分行号。§152–153 的 `136/142` 是当时脚本的结果。该版本跳过了复原端同行，却把原版最早锚点 `lo` 同行的 6 对全部计为顺序一致。地址只用来稳定输出，无法据此判断源码先后。

〔观测〕按 [v2 脚本](../tools/file_structure.py) 重算 Linux 2.0.60 的 [21 个模块](../fixtures/file_structure.tsv)。239 个同锚组中，176 组只含一个二进制起点且能按 S/W 定位。按模块取这 176 组的相邻对，得到 155 对。

| 相邻对 | 数量 | 核对方法 |
|---|---:|---|
| 原版最早锚点同行 | 6 | `graphwar_game_state_manager.rs:256` 的 3 组形成 2 对，`graphwar_game_client.rs:152` 的 5 组形成 4 对。 |
| 复原端同行 | 13 | 关卡方法与生成回调 12 对，`GraphwarRootNode::ready` 与其闭包 1 对。 |
| 可比较的相邻对 | 136 | 130 对一致，6 对逆序。全部逆序对的锚点跨度重叠。逐对地址和两侧行号见表头。 |

〔观测〕全局指标沿用每个模块的全部两两组合。1,285 对中 31 对逆序，31 对的跨度均重叠。区间重叠只表示后一个最早锚点不晚于前一个最晚锚点。通过 [locs_of_func](../tools/loc_xrefs.py) 逐入口反查，这 31 对在各自主文件里均没有共同引用的行号。

〔观测〕“判定”列先标 [G1/G2](../fixtures/file_structure_gaps.tsv)，再按包含同模块 A 档的扩展序列比较。因而不能用某一标签的行数推算主口径的逆序数。旧表 3 行“顺序错”中，`0x3a5660` 和 `0x3caa20` 分别与父方法同一落点。后者是 [地址表](../fixtures/addr_pins.tsv) 登记的 `retain` 实例，只进扩展口径。`PlayerShowcase::on_text_change` 的 31–33 行落在 `ready` 的 18–52 行之间。另外 5 对逆序在判定列中优先显示为交叠。

〔观测〕以 `PlayerShowcase` 为例，[Mac 符号表](../fixtures/macos_symbols.tsv) 将 `ready` 归在 `IControl`，将 `on_text_change` 归在类型自身。Linux `ready` 在 `0x4e65eb`、`0x4e66e3` 两次调用同一个节点查询入口 `0x3ab490`，随后分支分别指向第 21 和 52 行的引用指令 `0x4e684d`、`0x4e686b`。加上第 18 和 22 行，实际引用集合为 {18, 21, 22, 52}。`on_text_change` 的 `0x4eff14` 和 `0x4eff61` 引用 {31, 33}。Android 的 [两个同名入口](../fixtures/denom_outside.tsv) `0x4408d8`、`0x448d10` 各自有相同的行号集合。

〔未知〕仅有这些行号无法区分内联、宏展开、共享调用和源码定义顺序。保留这 6 对以便核对原版调用者、符号和闭包父方法。未据此移动 Rust 方法。

```bash
python3 re/tools/test_file_structure.py
.reference/venv/bin/python re/tools/file_structure.py check --ours-so "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so"
.reference/venv/bin/python re/tools/loc_xrefs.py func 0x4e6480 0x4efd70
```

## 158. 准备页玩家行的四条刷新路径

〔观测〕[Linux 2.0.60 探针](../tools/setup_rows_oracle.py) 从 `0x4d3180` 运行到首次房主查询 `0x4d449d`，保留 §52 的报文入口。下表给出 `process` 调用三个方法的指令地址。一次更新只走其中一行。玩家没有队伍时跳过，只有新建行才查找队伍容器、挂树和绑定按钮。

| 行 | `update_soldiers` | `update_name` | `update_rank` |
|---|---|---|---|
| 一队新增 | `0x4d3fb7` | `0x4d3ff5` | `0x4d3a67` |
| 二队新增 | `0x4d421c` | `0x4d425a` | `0x4d42a0` |
| 一队保留 | `0x4d42d8` | `0x4d431c` | `0x4d4362` |
| 二队保留 | `0x4d439a` | `0x4d43de` | `0x4d4424` |

〔观测〕刷新行时同时持有玩家和队伍管理器的读借用。士兵槽更新期间队伍读计数增到 2，名字与段位的节点查询先于各自的读借用，写控件时仍持有借用。到 `0x4d449d` 时抽查的六个管理器读计数均归零。缺 `NameInfo` 时跳过写值，收到空串则清空标签。逐一撤去九个必需节点，原版均进入 `unwrap` 失败路径，位置分别为 `src/graphwar_setup_control.rs` 第 144、161、178、187、212、227、235、243、251 行。

〔观测〕在 `0x4c2140` 内，`RankIcon` 按 `Control` 查询。段位缺失、段位无贴图、正常命中分别在 `0x4c2380`、`0x4c252a`、`0x4c265a` 调用一次 `set_texture`。前两种使用 `res://hats//no_hat.svg`。四条行路径各自覆盖三种结果。探针替代了场景树、资源句柄和按钮注册，段位表用[资源记录](../fixtures/resource_truth.jsonl)的 22 个键和原版哈希函数构造。

〔逐位〕[60 步记录](../fixtures/setup_rows_truth.jsonl)共 63 次行刷新。前 24 步除新增段位字段外，原有字段逐项不变。记录含 `0..=21`、`22`、`u32::MAX`、`None`、换队、离队重用编号及先发段位后发玩家。〔观测〕[双端检查](../tools/setup_room_live.py)通过界面加入回环房间，以每批消息末尾的唯一房名在屏幕上更新作为同步条件，读取真实行实例、标签、可见位和贴图资源名。Linux 原版、复原开发版和玩家版各通过 2,848 项行检查，另复跑了 21 步消息和 9 个房名状态。〔未知〕不同平台的调度时序、像素一致性以及仅凭相交行号无法确认的源码声明顺序。

〔观测〕[启动注册记录](../fixtures/gdext_registration.tsv)还区分了同一模块的宏产物。`0x4bd030` 和 `0x4bd280` 分别提交 `ITraitImpl` 与 `InherentImpl`。`0x4bce80` 写方法和常量两个回调，`__register_constants` 本身在 `0x4b8a50`。已修订[旧锚点表](../fixtures/setup_control_anchors.tsv)，删除按旧假设手写的重复模拟。

```bash
for t in setup_rows_oracle setup_control_oracle graphwar_nodes_oracle resource_oracle gdext_registration; do
  .reference/venv/bin/python "re/tools/$t.py" --check || exit 1
done
cargo test --offline --test setup_rows_truth --test setup_control_ownership_truth
unshare -Urn sh -ec 'ip link set lo up; python3 re/tools/setup_room_live.py --check'
```

## 159. 实体贴图创建与布局的顺序

〔观测〕在 §157 的两对 `EntityDrawer` 线索中，`update_sprite` 和 `get_entity_skin_sprite` 的下列调用均来自 Linux 2.0.60 `process`（`0x4b4b60`）。[节点探针](../tools/entity_sprite_oracle.py)在原版执行中按实体和分支检查指令次序。刷新标志为真时，命中一层立即执行该层右侧操作，缺层就继续。查询名字标签在三层之后。

| 层 | 存活或尚无生命记录时查询 → 更新 | 已死亡时查询 → 隐藏 |
|---|---|---|
| 皮肤 | `0x4b5069 → 0x4b50a1` | `0x4b51df → 0x4b5215` |
| 脸 | `0x4b50c1 → 0x4b50f9` | `0x4b5236 → 0x4b526c` |
| 帽子 | `0x4b5119 → 0x4b5151` | `0x4b528d → 0x4b52c3` |

〔观测〕没有刷新标志时存活实体跳过布局。死亡实体仍从 `0x4b52df` 取名字标签，命中后才在 `0x4b5306` 读死亡 tick。新建精灵时，外观表的读借用跨过挂树和缓存插入。标签路径同样持有士兵、名字、颜色三张表。更新精灵和标签各在 `0x4b9593`、`0x4b988d` 重查队伍视角。四次清理期间位置管理器的读计数为 2，生命管理器为 1。

〔观测〕取不到精灵时跳过该层。已取得精灵但引擎返回空纹理时，`0x4b97d9` 指向 `src/entity_drawer.rs:192:50` 的 `unwrap` 失败。〔逐位〕[布局探针](../tools/entity_layout_oracle.py)另将引擎提供的宽度设为零，在 712.25 × 427.75、未镜像的六个精灵上读到两轴缩放 `0x7f800000 / 0xff800000`。这是刻意构造的接口输入。正常贴图的尺寸未改动。

〔观测〕[回放对照](../tools/replay_scene.py)仅操作 `1782640359` 的临时副本，按贴图名筛选士兵以避开靶子遍历顺序。监听场景树 `node_added`，在脸部加入时读皮肤、在帽子加入时读前两层、在名字加入时读三层。修订前 `899312b3` 的玩家版在第一处仍保留默认缩放，模拟开场死亡时仍然可见。此时原版已分别缩放或隐藏。修订后，原版、开发版、玩家版在保留生命事件、全部移除、全部设为死亡和只保留死亡事件四组中，挂树观察与两个检查点的可见性均一致。三份回放另各核对 15 个界面样本。

〔未知〕该差异能否持续到屏幕呈现。节点信号只证明同一帧内的状态，不据此认定存在屏幕闪烁。§157 的区间交叠也不足以确定方法的源码声明次序。

```bash
for t in entity_sprite_oracle entity_layout_oracle entity_ring_oracle drawer_callbacks; do
  .reference/venv/bin/python "re/tools/$t.py" --check || exit 1
done
unshare -Urn sh -ec 'ip link set lo up; python3 re/tools/replay_scene.py --check --check-life'
unshare -Urn sh -ec 'ip link set lo up; python3 re/tools/replay_scene.py --check --check-life --client .gw2-build/client'
```

## 160. 名字编辑与外观预览

〔观测〕Linux 2.0.60 的 `PlayerShowcase::ready`（`0x4e6480`）两次查 `PlayerNameLineEdit`。在 `0x4e65eb` 和 `0x4e66e3` 让查找返回不同的对象，只有第一个收到档案中的名字（`0x4e6649`），只有第二个连接 `text_changed → on_text_change`（`0x4e672b / 0x4e675c`）。写文本时档案有一个共享借用，两次查找时均无借用。连接返回 0 或 31 均只尝试一次。第一次查找、信号连接和信号响应是三件事，不能用 Location 最小行号直接排列方法。

〔观测〕用原版指令执行空串、Unicode 和重复同名编辑，两组共 6 次。`on_text_change`（`0x4efd70`）每次都先保存（`0x4efeb5 → 0x417560`），再使变更计数加一。`process`（`0x4e68f0`）在树中不可见时跳过根节点查找，重新可见且计数变化时先排队重绘（`0x4e6a69`），再更新 `self+0x18`（`0x4e6a77`）。缺根节点时四个方法的解包失败分别指向 `player_showcase.rs` 的 18、31、59、72 行，缺第一个或第二个输入框指向 21、52 行。

〔观测〕`draw`（`0x4e5400`）先读皮肤、脸和帽名（`0x4e5580 / 0x4e5617 / 0x4e56bb`），再依次查三张贴图表（`0x4e5760 / 0x4e5928 / 0x4e5ad8`），最后取控件尺寸（`0x4e5cbd`）并画存在的层。三层有无的 8 种组合均核对调用次序、借用、矩形、白色调制和两个布尔参数。原版探针替代 Godot 对象与文件系统，缺层用合成表模拟，未测 GPU 像素。

〔观测〕另在独立用户目录启动原版、开发构建和玩家构建。检查首次载入 `初始 Ω`、真实连接、给 `LineEdit.text` 赋值不落盘，手动发出信号则在返回前改写名字。每次先写入哨兵，防止重复同名时读到上一次的结果。玩家构建严格核对 12 类、25 个注册方法及 27 项场景观察。〔未知〕编辑信号手动发出，未覆盖各平台输入法。

```bash
for t in player_showcase_oracle player_config_oracle player_grid_oracle; do
  .reference/venv/bin/python "re/tools/$t.py" --check || exit 1
done
unshare -Urn sh -ec 'ip link set lo up; python3 re/tools/classdb_scene.py --check'
unshare -Urn sh -ec 'ip link set lo up; python3 re/tools/classdb_scene.py --check --exact --client .gw2-build/client'
```

## 161. 棋盘绘制与新曲线的第一帧

〔观测〕Linux 2.0.60 的 `GraphwarPlane::draw`（`0x4b5df0`）从 `0x4b5f23` 到 `0x4b6d26` 持有后端的可变借用。画布和曲线分别取控件尺寸（`0x4b5fbe / 0x4b60ce`）和队伍概览（`0x4b5fd3 / 0x4b60e3`）。`0x4b607d` 变换画布，`0x4b6147 → 0x499050` 变换已有曲线。没有客户端时清线，有客户端时才继续画边界和轨迹。

〔逐位〕[8 组尺寸对](../fixtures/plane_transform_truth.jsonl) 先在原版建立一条线，再让两次取尺寸返回不同的值。`750×600` 与 `300×90` 分别得到中心 `(375,300)` 与 `(150,45)`，横向缩放为 15 与 6。Rust 对比中心与缩放的 f32 位型，包括正负零。负宽度只用作运算探针。

〔观测〕[有客户端的探针](../tools/plane_draw_oracle.py) 让原版解码合成报文、采样 `y=0`，控制小数时刻和 Godot 接口。函数、士兵、颜色、时钟依次查找并借用，直到 `0x4b6bd8 → 0x4993c0` 画完彗星头才逆序释放。轨迹数据锁覆盖补点和淡出。随后 `0x4b6c83` 查模式，`0x4b6cee` 写坐标轴。四种模式值都做了检查。

| 整数 tick | 该次调用记录（小数部分固定为 0.25） |
|---|---|
| 100 | 变换并移除初始化留下的线 |
| 101 | 新建并写入 37 点，当次未对新线设置位置、宽度、缩放或连接方式 |
| 102 | 先变换，再补 30 点 |
| 108 | 补完余下的 147 点，共 214 点，已进入视觉淡出期 |
| 168 | 先变换，再移除 |

〔观测〕双端 headless 场景打开冻结回放 `1782640836` 并解除暂停。在第一条新 `Line2D` 入树后的两次 `process_frame` 读属性。原版第一帧仍在原点、宽 10、缩放 `(1,1)`，第二帧才居中、宽 0.125、缩放 `(w/50,-w/50)`。`f9ce0da9` 玩家构建第一帧就居中，坐标轴还随棋盘每帧重绘。修订后两类构建都与原版一致，布局稳定至第二次采样间棋盘持续绘制，坐标轴无额外重绘。点数受时钟影响，只检查已补点且不回退。退出时按实例 ID 等待仍在播放的生成器释放。〔未知〕未测首帧是否在特定 GPU 上可见。

〔观测〕另核对 `ready` 的三次后端订阅各自借用、`process` 的共享借用、缺根节点和创建图像失败的原版路径，见[场景订阅](16-client.md#105-棋盘与特效的场景订阅)和[障碍图](08-plane.md)。局部更新事件由订阅回调交给 `0x4be3e0`，保留在队列中到 `process` 消费。§157 的源码行区间交叠不能推出 `draw` 与局部更新事件在文件里的先后。

```bash
for t in plane_draw_oracle plane_disconnect_oracle plane_oracle obstacle_drawer_oracle obstacle_lifetime_oracle drawer_callbacks; do
  .reference/venv/bin/python "re/tools/$t.py" --check || exit 1
done
unshare -Urn sh -ec 'ip link set lo up; python3 re/tools/replay_scene.py --check --check-lines --check-life'
unshare -Urn sh -ec 'ip link set lo up; python3 re/tools/replay_scene.py --check --check-lines --check-life --client .gw2-build/client'
```

## 162. 进入准备状态时的调用顺序

〔观测〕Linux 2.0.60 的 `GraphwarRootNode::process` 从 `0x3a6c0d` 取旧状态，到 `0x3a8a09` 才写回。进入 `Setup` 时，`0x3a6fdc..0x3a6fff` 把模式 1 分到战役，4 分到回放，0、2、3 共用 `0x3a72c6` 的房间准备页分支。战役先在 `0x3a7cd3` 调 `check_save_level`。只有旧状态为 `EndingGame` 时，才经 `0x3a7d03`、`0x3a7d33` 分别停客户端与服务器，再经 `0x3a899b` 切回选关页。两个停止调用各自持有后端的独占借用，到显示页面时已经释放。棋盘存在时，`0x3a89b5` 取得可变绑定，`0x3a89e7` 调 `GraphwarPlane::clear_state`，`0x3a89f8` 释放绑定。

〔逐位〕[分支探针](../tools/match_screen.py)在 Linux、Android、Windows 与 macOS 双架构的 2.0.60 映像中各跑 5 种模式 × 9 种旧状态，逐项比对[调用序列](../fixtures/setup_transition_truth.jsonl)及写回字节。无客户端时的旧状态空值取自各自的加载路径，macOS 为 `0xff`，其余为 `8`。每行另跑一次无棋盘路径，少掉的是绑定、清场和释放。下表按有棋盘的单个映像统计。

| 输入 | 行数 | 按执行顺序记录的操作 |
|---|---:|---|
| 旧状态已经是 `Setup` | 5 | 无 |
| 战役从 `EndingGame` 返回 | 1 | 检查存档、停客户端、停服务器、显示 `Campaign`、清场 |
| 战役从其余非 `Setup` 状态进入 | 7 | 检查存档、清场 |
| 回放进入 | 8 | 显示 `PlayScreen`、清场 |
| 其余模式进入 | 24 | 显示 `GameSetup`、清场 |

〔观测〕同一探针重跑对局中的 180 种组合，原有 [45 行记录](../fixtures/match_screen_truth.jsonl)逐字节未变。另跑 macOS 2.0.53、54、57 双架构，所列分支相同。探针从后端轮询后开始，广告节点置空，在调用边界记录被调项。〔未知〕没有观测到正常玩家操作能否在主菜单或玩家设置模式收到 `Setup`。

〔逐位〕[战役探针](../tools/check_save_level_oracle.py)另从 Linux 的上述旧状态读点执行，保留实际的模块查询、胜方读取、`check_save_level` 与嵌套存档逻辑，拦截停止调用、切屏和 Godot 接口。与[直接调用的 65 例](../fixtures/check_save_level_truth.jsonl)比较，模块访问序列、打开方式、写入字节、关闭次数、解锁上限完全一致。旧状态已是 `Setup` 时，外层直接跳过存档检查，直接调用也没有文件操作。胜方门槛见 [§103](#103-战役胜利后的存档时机)。

〔观测〕[实机场景脚本](../tools/campaign_scene.py)从关卡开始操作。胜利后自动返回、手动返回、保留更高进度、失败后返回、开局主动退出共五组。比较同一次运行中 `EntityDrawer` 直属精灵的实例号、删除队列和可见标记。原版在选关页 `visibility_changed` 及返回稳定后保留同一批 4 个精灵，命中样本中 3 个自身可见，父页面隐藏。重开第一关的三组在新一局稳定后全部换成新实例。旧发行包 `c7fa79fa` 自动返回时切屏前已将 4 个全部标为待删，手动退出在切屏后删除。当前开发版与发行版均与原版相符。只测了上述时点，未确定重开时具体哪一帧替换精灵。第八关发行版一次运行有两条多边形三角剖分失败的引擎诊断，原版也有此类历史记录。〔未知〕两端独立生成地图，不能确定触发条件是否相同。

```bash
.reference/venv/bin/python re/tools/match_screen.py --history --check
.reference/venv/bin/python re/tools/check_save_level_oracle.py --check
cargo test --offline --test root_foundation_truth
unshare -Urn sh -ec 'ip link set lo up; python3 re/tools/campaign_scene.py --check'
unshare -Urn sh -ec 'ip link set lo up; python3 re/tools/campaign_scene.py --check --client .gw2-build/client'
```

## 163. 房主回到大厅后的广播记录

〔观测〕Linux 2.0.60 的 `GraphwarBackend::stop_client`（`0x5147f0`）断开并释放客户端与回放器，`stop_server`（`0x514860`）停止本地服务器，均保留 `+0x110` 的局域网广播器。`start_lan_broadcaster` 在 `0x514eb4` 检查空槽。槽已存在时 `0x514ebb` 直接跳到返回路径。广播器内的本机房间信息和收到的房间表是两份数据。后端只在 `Setup` 更新本机房间信息，离开该状态仍可沿用上次的内容，见[验证 §51](#51-本机服务端与房间广播)。

〔观测〕[原版实机对照](../tools/lan_return.py)只在私有回环网络运行。以两组真实按钮驱动自建房间，在原版后端入口和返回处依次读取客户端、服务器和 LAN 槽的判别值。两个入口的调用顺序不同。

| 玩家操作 | 返回大厅途中原版调用顺序 | 回到大厅 |
|---|---|---|
| 单人房准备页 `exit_game_setup` | 停客户端、停服务器、请求广播器 | 两个会话槽为空，保留 1 人的 `Setup` 记录 |
| 加入一名电脑玩家，开局确认 `exit_play` | 请求广播器、停客户端、停服务器 | 两个会话槽为空，保留 2 人的 `Setup` 记录 |

〔观测〕两次 `exit_lan_lobby` 都调用 `0x514d20`，LAN 槽由有房间变成空槽。此前将停服、清理棋盘、撤销广播合成单一操作的实现，导致 `c7fa79fa` 返回大厅后两组均观测不到发送尝试。现在按钮分别调用后端，按调用点即时生效。`server_lifetime_check.gd` 与 `selftest.gd` 同时核对端口或服务端槽确已释放、缓存仍在及退出大厅后的撤销。

〔逐位〕脚本只检查本次启动的测试进程发往 `ff02::1` 的 `sendto` 参数。每次在大厅观察 100 帧，原版和复原端各自的发送内容与本进程当局最后一次准备页内容逐字节一致。不同进程使用的端口可以不同。每次回到主菜单再观察 100 帧，均无此类调用。〔未知〕本机隔离环境的发送返回 `-1`，未检验其他机器收到数据或列出过期房间的情况。此处只涉及 LAN，Global 房间目录另走 Broker。

```bash
.reference/venv/bin/python re/tools/lan_lifetime_oracle.py --check
.reference/venv/bin/python re/tools/backend_lan_oracle.py --check
.reference/venv/bin/python re/tools/server_lifetime_oracle.py --check
unshare -Urn sh -ec 'ip link set lo up; .reference/venv/bin/python re/tools/lan_return.py --check'
unshare -Urn sh -ec 'ip link set lo up; .reference/venv/bin/python re/tools/lan_return.py --check --client .gw2-build/client'
```

## 164. 用调用点核对行号跨度重叠的入口

〔观测〕[边界检查](../tools/method_boundaries.py)沿用[文件内顺序](#157-文件内顺序检查的并列与交叠)的主口径。从 Linux 原版指令反查 176 组 S/W 入口引用的源码行集合，逐项检查起止行和行数。1,285 个同模块组合中有 31 对的首个锚点顺序与复原端相反，含 6 对相邻入口。31 对均有跨度重叠，但没有一对在本模块中共用同一行。这里统计二进制入口之间的关系，与[共享落点表](../fixtures/shared_entries.tsv)按复原端位置分组的 31 组分母不同。

〔观测〕[逐对记录](../fixtures/method_boundaries.tsv)按映像列出两个入口及由左至右的直接调用地址。各取 Linux、Android、Windows、macOS Intel 和 Apple Silicon 的 2.0.60 样本。每份样本能区分 32 个入口，其中 31 个按方法名匹配，1 个按回调槽匹配。Linux 用 `.eh_frame` 取得机器码范围。Android、Windows 分别取 ELF 符号长度和 `.pdata` 区间，核对名称时保留类型和 trait。macOS 用 `LC_FUNCTION_STARTS` 给出上界，按 `LC_DATA_IN_CODE` 排除 Intel 版根节点状态分派的 32 字节跳转表 `0x13298c`。Linux 先验证 `0x3c30c1 → [0x9bac98] → 0x3c2530`，同时解析相对跳转和 RIP 相对槽。

五份映像均有 12 对出现由左至右的直接调用，每份共 31 个静态地址。同一对的调用点可以处于互斥分支中。以下列出每个被调方法的静态地址数。

| 调用者 | 被调方法与静态调用点数 | 实际路径 |
|---|---|---|
| `GraphwarRootNode::process` | `check_save_level` 1、`get_media_storage_path` 3 | [战役存档](#162-进入准备状态时的调用顺序)、[媒体控制](../tools/media_drop_sites.py) |
| `GraphwarSetupControl::process` | `update_name`、`update_rank`、`update_soldiers` 各 4，`connect_entry_buttons`、`is_leader_local` 各 2 | [两队的新行和保留行](#158-准备页玩家行的四条刷新路径) |
| `EntityDrawer::process` | `update_sprite` 3，皮肤、脸、帽子、名称标签的四个获取方法各 2 | [逐层布局](#159-实体贴图创建与布局的顺序) |

〔观测〕另外 19 对未解出上述直连。以下三类关系可以从回调表或其他调用者复核。

- `GraphwarRootNode::ready` 的主体是 `0x3a2e10`。W 档 `0x3a5660` 在[按钮表](../fixtures/button_callbacks.tsv)中是 `command_sender` 的 `FnMut` 槽，和主体共用复原端方法行号。Windows 的 `ready` 经 `0x1801c3f8f` 引用表 `0x1814ead10`，`+32` 指向 `0x1801c5bb0`。五份映像均核对了主体引用、捕获大小及两类入口。
- `GraphwarPlane::obstacle_partial_update_event` 的调用者可追到 [`ready` 的两个障碍事件订阅](../fixtures/drawer_callbacks.tsv)。增加和破坏障碍的两个表共用 `FnOnce` 与 `FnMut` 入口，清空障碍另用一对。Windows 的前两个表为 `0x1814d5668/0x1814d56a8`，两条调用指令 `0x1800e3810/0x1800c688a` 均到 `0x1800cc5c0`。Linux 的两条指令为 `0x4d8ebe/0x4b829b`。
- Linux `PlayerShowcase::on_text_change` 的 `ptrcall` 路径由 `0x4f0087` 进入 `0x4223f0`，在 `0x42246b` 调用 `0x4efd70`。`varcall` 路径由 `0x4f0168` 进入 `0x42af80`，把 `0x435250` 作为栈参数交给 `0x41d5c0`，经 `0x41d69b` 间接调用后在 `0x4352ad` 进入同一方法。实机名字变更见[外观预览](#160-名字编辑与外观预览)。

〔未知〕表中的 `-` 只说明扫描范围内没有解析到选定的转移指令。寄存器派发、内联与方法原始定义顺序仍不能凭此判定。保留现有源码排列和顺序统计。

```bash
python3 re/tools/test_file_structure.py
for t in button_callbacks drawer_callbacks player_showcase_oracle media_drop_sites method_boundaries; do
  .reference/venv/bin/python "re/tools/$t.py" --check || exit 1
done
```

## 165. 在结算之前预测录像字段

### 165.1. 输入边界

〔观测〕[§65](#65-房间终点与录像终点) 的旧驱动按已知 `FunctionPoints` 切批并从 `FunctionActive` 推回执行时刻。这里单独做一次前向实验。`re/tools/prefire_corpus.py` 按文件顺序读到 `CalculatingResults` 就发出输入请求。`prefire --predict` 的标准输入只有以下内容。

- 开局白名单字段，包括模式、队伍、士兵、位置、初始生命、皮肤和障碍。后续只传已发生的实体移除和逐批出手。模式、位置等若中途更新，这个驱动会拒绝继续。
- 自上次 `TurnCountInfo` 开始，按 `TurnInfo` 公告顺序跳过士兵 0 并剔除已移除的士兵。每名射手取该回合最后一个 `FunctionInfo.function`。明确的空字符串有效，缺记录报错。每批从相对时刻 0 开始调度，死亡和挖洞由各自的模型推进。

〔观测〕预测进程退出后再由 `--grade` 读原始窗口。文件名、修正文本、端点、墙钟、实测死亡和弹坑都不传给预测进程。已知回合边界、轮到谁和提交原文，不预测玩家操作、服务器时间或谁能活到下一回合。比较沿用 `fire/default` 的字段投影和块内比较器。

〔逐位〕401 份录像中 287 份出现结算起点。1,089 次请求包括 8 个完整空窗口和 `1782762445` 截至同步阶段的一发。剩下 282 局、1,080 批的 1,290 发，顺序、原文和起点均与事后读到的值一致。130 个多人批中 86 批不是编号升序。〔观测〕有 6 发原文为空，另有 15 条 `FunctionFire` 在窗口内才出现。仅看提前提交的公告会漏人。见 Linux `0x470eb0` 进入计算后逐个发布剩余提交及 §37。

### 165.2. 固定整局的两种位置假设

〔推断〕沿用 §65 的出生式和 ±32 搜索。对每个接收分量保留所有不同的服务端 f64，并数出各自对应多少个 `k`。对照组只替换唯一候选。另一组取支持数最大的候选，并列时选最接近接收值的，再并列取数值较小者。每局第一次出手前固定所有位置，整局不换。〔未知〕实际随机输入、拒绝采样的条件分布及各局平台。支持数仅是均匀取样假设下的权重。

〔逐位〕Linux `0x504500 → 0x5041b0` 扩到 ±128，分别走 `PosInfo.pos_x/pos_y` 和 `FunctionPoints.start_x`。1,588 个实体的 3,176 个坐标分量，两条通路的接收值相同，候选位型、计数及两组选择与 Rust 一致。282 个分量有多解，85 个分量的候选支持数不等。45 个分量的选择发生变化。共有 49 批至少一名射手的起点选择不同。

| 固定规则 | 内容吻合 / 1080 | 两轴均唯一 / 889 | 变更射手 / 49 | 每批都吻合的局 / 282 |
|---|---:|---:|---:|---:|
| 唯一候选 | 1010 | 888 | 15 | 249 |
| 按支持数 | 1032 | 888 | 37 | 257 |

〔观测〕[汇总](../fixtures/prefire_corpus.json)中对照组逐批复现 §65 的 `placement` 内容、顺序和种类判定。支持数规则新增命中 25 批，丢失 3 批。其中 13 个新增命中来自同一局，整局新增 9 局、丢失 1 局。两组都在同一冻结语料上测量，不能换算成新录像的预期准确率或源码完成率。三轴护栏不变。

### 165.3. 原版两端复查

〔观测〕旧探针在 Python 数学函数异常时以 NaN 代替结果。`1782641048/0` 的 170 字节原文含指数上溢，旧探针生成 `+ NaN` 和 1 个点。房间与接收端分别按 ELF 要求绑定 `exp/log/log10/sin/cos/tan/pow@GLIBC_2.2.5`，保留宿主原始返回值。只在这些模拟器实例内改动导入，未改上游。发送侧生成 `+ 1.537` 和 5,833 个点。只改发送侧时，重算后的录像末点仍错。长表达式在 `0x3dee00` 和 `0x3d3630` 用稀疏跟踪，检查超时及返回地址。

〔逐位〕`re/tools/prefire_native.py` 事后复核所有改变命中判定的 28 批。13 名射手、45 对合成输入字由原版 `0x465a70` 在无障碍、无其他实体时生成对应位置。每批分别将两组起点和原提交送入 §65.1 的原版房间和接收端。使用开局障碍及各自模型**此前预测**的弹坑，隔离本发，不复制原局的其他射手及同步时序。56 次运行的修正文本、起点两轴、录像末点横坐标、爆炸两轴分别与对应预测吻合。`1783011910/2` 略去旧洞时采 6,372 点，加回各自预测的洞后采 6,404 点。`1782641048/0`、`1784121654/1`、`1793884817/2` 三批均为加权后失配，保留为反例。原版复查只检验分歧路径，不加入前向计分。

沿用 [AGENTS.md §3](../../AGENTS.md) 的 Cargo 环境和 §65.3 的宿主数学库。`--original-jobs` 启用事后原版抽取，省略时仍重算匿名预测、原版编解码和全量评分。

```bash
P=$PWD/.reference/venv/bin/python
B=$CARGO_TARGET_DIR/release/examples
R=.reference/replays/gw2-replays-snapshot/replays
D=$(mktemp -d)
python3 re/tools/test_prefire.py
cargo test --offline --example prefire
cargo build --release --offline --example prefire --example replay_attrib
"$B/replay_attrib" --dir "$R" --drive fire --policy default --recording --json "$D/control"
"$P" re/tools/prefire_corpus.py --binary "$B/prefire" --json "$D/control" --original-jobs 3 --check
for x in room_cycle input_room function_request removal client_function recording_endpoint plane_draw audio_control; do
    "$P" "re/tools/${x}_oracle.py" --check || exit 1
done
```

相同开局分支若允许使用上一批的爆炸反馈，见[§286](#286-用前一窗口的爆炸坐标筛选开局分支)。

## 166. 发射求解与结算时使用的管理器

〔观测〕Linux 2.0.60 同一个双连接房间分别走 `fire_functions`（`0x470eb0`）和 `execute_results`（`0x472470`）。[原版探针](../tools/result_scope_oracle.py)记录管理器取回时的指针、各 `RefCell` 的借用计数，以及求解和事件写入前的计数。[14 行样本](../fixtures/result_scope.jsonl)里正槽号表示共享，负槽号表示独占。房间状态管理器 #7 在直接调用期间一直独占，已从各行省略。`held` 是实验主动锁住的无关管理器。

### 166.1. 先修正表达式再求解

- 〔观测〕`0x470f06` 发布计算状态。`0x470f8a` 按待交序列补发 `FunctionFire`，进入求解时原序列长度为零。#13 在本轮校正期间保持共享借用。逐个读取位置 #6、队伍 #10、原文 #8，写回 #8 时仍共享 #6 和模式 #15。
- 〔观测〕普通模式缺位置或队伍时不写校正。文本缺失则按空串校正，样本中为 `" + 0.000"`。微分模式在缺位置时仍原样写回 `"0"`。两条写回分别为 `0x471319` 和 `0x471270` 到 `0x455e30`。校正与产生轨迹是两步，缺位置的两个样本都没有轨迹。
- 〔观测〕随后按 #12、#6、#11、#13、#8、#10、#15 取障碍副本、位置、生命、回合、函数、队伍与模式。`0x471825 → 0x3c2bc0` 时这些管理器都已解除借用。空结果在 `0x471acc` 直接进执行。非空时每个 `Path` 走 `0x471a88 → 0x456810` 写点，等待连接 11、12 同步。双人样本覆盖 [71, 74] 与 [74, 71] 两种原版桶序，复原端按本次开火前已公布的顺序选行。

### 166.2. 一次计算期限，逐条读取当前 tick

〔观测〕先清旧触发器（`0x47248e`），取一次 #1（`0x47249f`）得 `T`，排定 `max(T + 1, 各条 Path 的 T + 120 + ⌊L/30⌋)`。加法按 u32 回绕，比较按无符号值。`T = 120` 时无轨迹、只有零点轨迹、含 30 点轨迹的样本分别为 121、240、241。进入逐项派发时管理器内结果向量的容量与长度都为零。

| 结果 | 取 #1 的位置 | 在求解器输出顺序中执行的操作 |
|---|---|---|
| `Path` | `0x47282d` | `0x4728c9 → 0x456b80` 写激活 tick。有点才访问 #14，空点且存在函数槽仍发 `FunctionActive` |
| `Hit` | `0x472a58` | `0x472ad8 → 0x453de0` 给 #11 排队死亡，随后才查 #6。有位置时取 #17 和 #14，仅已登记特效才独占 #14 |
| `Obstacle` | `0x472c8a` | `0x472d19 → 0x3f20f0` 在 #12 排队挖洞 |
| `Miss`、`Count` | 无 | 此处跳过，均不生成事件 |

〔逐位〕混合输入含 9 条记录。把上述 8 次读取依次设为 200 至 207，原版与复原端的结束期限为 321，激活为 261、267，三次死亡为 266、265、270，挖洞与末点爆炸均为 268。这里只比较整数。〔观测〕[房间测试](../tests/room_cycle_truth.rs)还逐行比较队列载荷、剩余结果与同步状态。旧实现 `a374804f` 在人为独占 #17 的发射样本和独占 #12 的空轨迹样本均会提前借用失败。〔未知〕正常房间中能否产生这样的嵌套借用，或在一个同步调用中读出不同时间。

### 166.3. 复跑

`result_scope_trace.py` 只启动本地未优化 Linux x86-64 测试程序。它记录直接取用与指定的读写点，对每个已取回的 `Rc` 核对借用计数。它合并两种模式的写函数点和两类特效点，不计原版单独记录的清表、状态与补交点。固定时钟 7 行发射、6 行执行及变动时钟 1 行分别比较 168、70、37 个位置。变动时钟只在本地测试进程的 #1 查表返回时设置 `current_tick` 字段，离开时恢复 120。旧探针替换同名方法的返回值，无法截获直接读字段的路径。对照优化库的引用和轨迹所有权见[§241](#241-从求解到回合结束的轨迹与引用)。

```bash
.reference/venv/bin/python re/tools/result_scope_oracle.py --check
cargo test --offline --test room_cycle_truth uses_only_the_required_managers
.reference/venv/bin/python re/tools/result_scope_trace.py --check
```

## 167. 客户端下行取用顺序与入队前后

〔观测〕Linux 2.0.60 的 `0x3e2830` 接收事件、队列和容器弱引用。复原端网络与回放共用这个入口，直接借用同一组管理器。去掉了把一次借用拆成多次查表的 `ServerRemoteHost` 和中转分派。保留 §77 所见的 `handle_function_points_event` 父方法。`ModuleContainerRemoteHost` 现在只在非玩家构建中用于观测。〔未知〕闭包父方法的精确参数声明。

**两套输入各自回答什么问题**

- 〔观测〕[原分派夹具](../fixtures/remote_dispatch_truth.jsonl)的 133 行覆盖显式、默认和特殊首字。原采集替换过管理器或给定采样结果。复原测试从真实队列与管理器状态回推可见效果，不能用这种回推证明每个调用点。保留人工点列以独立检查裁剪。
- 〔观测〕[完整客户端](../tools/server_delivery_oracle.py)从其中取 97 行、41 个显式 tag，另给 `FunctionActive` 一次缺槽输入。每行新建原版 22 槽客户端。控制时钟、系统随机来源、线程与输出，分派、管理器、轨迹计算及入队走原版。在订阅者执行前取主队列 127 条、暂存区 3 条，以 `0x504500` 序列化。[98 行结果](../fixtures/server_delivery.jsonl)按解析后的载荷核对，未比较 JSON 键顺序。机器人取名用 `0x4790fe` 处记录的随机字复跑。
- 〔观测〕另用原分派环境，逐个去掉直接依赖、预先只读借用、预先可写借用。112 个样本与类型组合共 336 次。缺模块全部到 `unwrap`。其余两列有 88 组两次都在可写借用失败，19 组通过后在只读借用失败，2 组两次通过，3 组分别在可写、只读借用失败。最后两类对应忽略校时和先查再写生命。仅比较中止种类，未把故意持有冲突借用解释成玩家现场崩溃。
- 〔观测〕[独立跟踪](../tools/server_delivery_trace.py)只接入本机编译的测试子进程。由符号表取直接返回地址范围，检查管理器取回、求值与写回入口共 121 次及当时已取回对象的借用计数。6 次轨迹分派都经过父方法，其中 4 次进入计算器。`0x3e2c1a..0x3e4522` 可写借用第 8 槽，跨过队伍、模式、`0x3e2d35 → 0x9bac98 → 0x3c2530`、方向裁剪和 `0x456810`。左、右两队使用带斜率的修正式，普通模式和微分模式都取样。`0x3e2d3b` 的四列原始长度为 3201、2083、2241、2134。裁剪后为 961、1074、0、0。原版和复原端的各列长度及按小端坐标字节计算的 FNV-1a 64 摘要相同。反向区间写入空向量，缺函数或队伍则没有写回。摘要一致不能推广到未测函数。

**差异复现**

〔观测〕`4c4f4b4c` 在相同借用探针下有 28 项不同，涉及障碍 10、时钟 8、函数 8、位置 2。例如，`0x3e2893` 先取时钟，`0x3e28ac` 再查状态，状态 4、5 跳过时钟可写借用。生命在 `0x3e3912` 查待处理项，释放后才可能借时钟和写生命。重复障碍销毁在 `0x3e2ebb` 已经要求可写借用。

〔观测〕同一旧版收到 `TimerInf` 和截止值 4500 后留下 `(0,0)`。原版 `0x3e3558..0x3e35a1 → 0x463170` 将开关和**收到的原值**都交给回合管理器，`0x4631be / 0x4631c2` 存为 `(0,4500)`。`0x4631fe..0x46321d` 重新发布的 49 号事件仍为 `(TimerInf,0)`。只看队列会漏掉字段差异。〔未知〕普通服务器是否会给无限时模式发送非零值。

**复跑**（仓库根，Cargo 环境见交接）

```bash
P=.reference/venv/bin/python
"$P" re/tools/remote_dispatch_oracle.py --check
"$P" re/tools/server_delivery_oracle.py --check
cargo test --offline --test remote_dispatch_truth --test remote_manager_wiring --test remote_output_truth
"$P" re/tools/server_delivery_trace.py --check
```

## 168. 点击回放后由谁决定切屏

〔观测〕[回放按钮](../tools/replay_start_scene.py)用 2.0.60 的列表行点击发出事件，按帧记录根节点、后端、面板和音频。点击时仍是列表。一次启动准备好播放器和按钮，接下来的常规帧才根据客户机状态切屏。修复前的 `270a03e1` 会提前进入对局、清图并多做一轮同步。

**启动和第一帧**

- 〔观测〕Linux `GraphwarRootNode::process`（`0x3a5760`）先逐条取 `+0x90` 的命令（`0x3a6d50 → 0x3faf60`），在取下一条前处理（`0x3a6d7d → 0x3b0830`）。再逐条取 `+0xa0` 的已读回放（`0x3a6dd8 → 0x3fa4a0`）。每取到一份，以独占借用调用后端 `start_client_to_replay`（`0x3a6e3d` 经 `0x9ba948 → 0x514f20`），释放后对存在的对局面板调用 `enable_replay_buttons`（`0x3a6e69 → 0x3d9b50`），再取下一份。
- 〔观测〕`0x514f6f` 经 `0x9bc458` 建客户端，`0x514f9a → 0x3d6d70` 建播放器。依次替换旧客户端和旧播放器（旧值析构 `0x5215a0 / 0x521930`），在 `0x51503c → 0x514d80` 重新订阅。两者具备才在 `0x515052 → 0x3d68b0` 前进到下一个检查点。复原端移除了仅为测试返回的启动步骤表，改查旧模块能否升级弱引用、订阅和实际时钟。
- 〔观测〕首帧和后续帧依次进入 `0x515dc0` 后端、`0x3dcbb0` 对局面板、`0x4c6f40` 回放列表、`0x4bfe10` 音频（调用点 `0x3a6a4e / 0x3a6aaf / 0x3a6b0b / 0x3a6b67`）。随后读取新旧状态并走第 162 节的切屏分支。后端自身执行时独占，对局面板和音频执行时共享，列表执行时空闲。
- 〔推断〕为根节点内的消费逻辑采用 `process_replay_button_pressed` 这个名字。第 75 节中的 Mac 2.0.53、54 有独立符号，但它们由旧点击体直接调用。2.0.57、60 已改发通道。不能从旧版推得 2.0.60 还保留同名独立函数，不增加指认数。

**进入状态的区别**

〔观测〕合成回放在 tick 10 给 `GameNameInfo`，从 11 起逐 tick 给状态。每个单状态一次，再测执行后结束、等待后结束同帧双击、执行同帧双击，共 11 组。每组观察按下当下和随后九次帧信号，原版和开发版另各取连续三次根节点处理。双击各启动两次，共用一次常规帧。执行后结束先停在执行检查点，等待后结束停在末条。

| 首帧处理所得状态 | 从列表进入时观察到的页面和副作用 |
|---|---|
| `Connecting` | 列表仍在，连接弹窗可见 |
| `Setup` | 进入 `PlayScreen`，随后清图 |
| `WaitingForFunctions` 到 `ExecutingResults` | 进入 `PlayScreen` |
| `EndingGame` | 保留列表和客户端 |
| `Disconnected` | 保留列表，客户端槽已空。帧末前态为 7，下次处理后为空 |

〔观测〕[探针](../tools/replay_start_scene.py)在自启子进程中读取原版入口与开发版调试符号，比较顺序、模式、前态、借用和客户端是否存在。断线析构按帧边界比较，原版有内联。无前态用各自菜单初值辨认（原版 8，本次开发版 255）。控件之间的显隐通知只比带次数的集合。玩家版仅核对场景和总线结果。〔未知〕内存布局不由这组调用证明，相同结果也不能证明析构代码逐条一致。

〔观测〕同一个短回放在旧版 `remote_output_scene.py` 默认小窗口下加载超时，调试栈见棋盘调整尺寸。用桌面尺寸仍可见提前切屏。修复后两种构建通过未改动的短回放输出与四种断线原因检查。〔未知〕尚无证据把所有小窗口卡顿归到这条路径。

**复跑**（场景工具在只有回环接口的网络空间内运行，开发库带调试符号）

```bash
P=.reference/venv/bin/python
"$P" re/tools/replay_callback.py --history --check
"$P" re/tools/backend_subscription_oracle.py --check
"$P" re/tools/match_screen.py --history --check
"$P" re/tools/replay_start_scene.py --check --trace-debug
"$P" re/tools/replay_start_scene.py --check --client .gw2-build/client
"$P" re/tools/remote_output_scene.py --check
"$P" re/tools/remote_output_scene.py --check --client .gw2-build/client
```

## 169. 初次暂停、静音与整库回放入口

**两个彼此独立的开关**

〔观测〕原版启动时到达检查点并暂停，干净配置下 `Master` 仍开着。再次按播放、暂停，看到的静音位依次为 0、1。Linux `0x3b1535` 限定模式 4。`0x3b157c → 0x3d6080` 在可变后端借用内切换时钟，`0x3b1588` 释放。随后独占音频（`0x3b15a7`），共享后端（`0x3b15d3`），查询 `is_paused`（`0x3b15f7 → 0x3d7630`），调用一次 `set_hidden_muted`（`0x3b1603 → 0x4bf000`），依次释放（`0x3b1608 / 0x3b160c`）。用户静音位仍参与或运算。第 168 节的单击执行组跟踪了这两次按钮操作。

〔观测〕[逐帧检查](../tools/replay_scene.py)在 `1782640359`、`1782640520`、`1782640836` 上各采 15 次。打开、前跳两次、后跳一次、播放、暂停、后跳、前跳。原版静音位串均为 `000000000011111`，旧开发版和玩家版均为 `111111110011111`。修复后与原版一致。回放版式隐藏 `FireContainer`，其子按钮本地可见、树内不可见、`disabled=false`。旧版多写了一次禁用。开发版自检另查 `live_fire_current` 在回放中返回假。这个辅助调用不能证明向隐藏按钮手动发信号的结果。〔未知〕总线状态不能说明每一刻都有音频输出，未比较设备录音。

**每个文件独立启动**

〔观测〕[全库工具](../tools/replay_openings.py)先核对冻结清单，每个文件、每种构建新建用户目录和进程。按回放按钮，等 15 帧，无行再等 15 帧。有行则检查可点击，发 `pressed`，记录当下和随后第 1、9 帧的页面与静音。第 10 帧若在棋盘，再比较精灵总数与可见数、计时文字、输入和发射、播放按钮。取的是 Godot 节点属性。

| 原版入口 | 份数 | 修复前玩家版 `270a03e1` 的差异 |
|---|---:|---|
| 无可点条目 | 11 | 同样无行。2 份空记录，9 份缺对局名事件 |
| 有条目，点击后仍在列表 | 14 | 进入棋盘并静音 |
| 有条目，点击后进入棋盘 | 376 | 静音且发射按钮被禁用 |

〔观测〕修复后两个构建均符合三组观测。376 份棋盘均为只读、显示播放图标。首次独立采样中，两种复原构建与原版分别有 38、44 份输入文本不同。逐份检查发现全部属于多候选。`1782642582`、`1782642880` 分别用原版与开发版各重开 12 次，各端都能看到 2、3 种文本，单候选对照 `1782640836` 均只有 1 种。

〔观测〕Linux 原版 `GraphwarFunctionInput::process` 在 `0x4fd7ff → 0x463460` 取本回合士兵，查到主人时在 `0x4fd96b / 0x4fd97c` 写入控件的有效位和士兵编号。中间的 `0x4fd974` 写栈上临时值。旁观回放没有本地真人优先命中，遍历次序会影响最后的选择。〔推断〕候选按第一检查点和同刻开始处理的连续文件前缀计算，按 `TurnModeInfo` 区分顺序和同时行动，按 `TurnInfo`、`SoldierInfo`、`EntityRemoved` 筛选，使用 `FunctionInfo.function` 原文。297 份只有一种可显示文本，其余 79 份各有 2、3、4、5、8 种（分别为 60、11、3、1、4 份）。各端单独检查文本 SHA-256 属于该集合，其余字段逐项比较。〔未知〕不能由集合相同推得两次进程选择同一士兵、各候选等概率或整局重放相同。

**复跑**（只有回环的环境，`--case` 可重复传入以缩小范围）

```bash
P=.reference/venv/bin/python
"$P" re/tools/replay_openings.py --check --jobs 4 --client client --client .gw2-build/client
"$P" re/tools/replay_scene.py --check --check-life --check-lines
"$P" re/tools/replay_scene.py --check --check-life --check-lines --client .gw2-build/client
"$P" re/tools/dual_end_replay_truth.py --headless --no-build --client .gw2-build/client
```

## 170. 输入框选择士兵和写入回合号的时机

〔观测〕[逐帧检查](../tools/function_turn_scene.py)从第 169 节的多候选继续追踪，使用真实列表和输入控件。每次以 `stay` 为旧文本，从按下回放按钮到第七次帧信号，记录每次 `GraphwarFunctionInput::process` 内的查询、士兵向量、实际取文目标和 `set_editable`。原版取 Linux 2.0.60 的入口和偏移，开发版用自己的符号和字段偏移。两端分别查输入控件的当前士兵、上一次开始编辑的回合号和各管理器的借用计数。只观察调用，不改表顺序。

**可观察的先后**

- 〔观测〕`0x4fd4a0` 在 `0x4fd67f / 0x4fd6d4` 取回合、士兵管理器，依次持有只读借用。在 `0x4fd729 / 0x4fd762 / 0x4fd79b` 取本机玩家、电脑玩家、游戏状态。`0x4fd7cb..0x4fd7e8` 根据 `WaitingForFunctions` 和回合计数判断是否需要开始编辑。取士兵向量时未持有本机玩家和游戏状态的借用。
- 〔观测〕`0x4fd7f3` 清除当前士兵标志，随后 `0x4fd7ff → 0x463460` 取列表。只有查到主人时才把士兵写进 `+0x30 / +0x34`。遇本机非电脑玩家停止，否则保留最后一个有归属的候选。`0x4fdb44 → 0x46bb90` 查询函数管理器，即使没有候选或本机仍在同一回合编辑也取。是否读具体文本另判。
- 〔观测〕本机真人在新回合先写 `+0x38 / +0x3c`（`0x4fdc06 / 0x4fdc16`），然后才在 `0x4fdc25 → 0x4565f0` 读文本。旁观者从 `0x4fdb9c` 读。刷新可编辑性时以及之后查模式时，后端、回合、士兵、函数四处共享借用仍在。释放位置 `0x4fe45d / 0x4fe4dd / 0x4fe504 / 0x4fe532`。有图标按钮才查模式（`0x4fe1ea / 0x4fe21d`）。
- 〔观测〕旧开发库 `59202de5` 的本地样本第一次读函数时，两个输入字段均空，原版已分别写入士兵 101、回合 0。旧库在设置可编辑性时四处借用全空，第二帧取列表时仍带旧士兵。修复后检查了每次写入的相对时机。〔未知〕这些先后差异在普通游玩中是否造成过可见故障。

**输入与对照范围**

| 合成记录 | 首次处理和后续状态 |
|---|---|
| 本机真人，有函数或缺函数 | 读原文或置空。首次先禁止再允许编辑，同回合不再读文本 |
| 本机真人，处于同步阶段 | 不改原文和初始可编辑性，不写回合号 |
| 本机电脑、其他连接 | 同步原文并只读。另测缺函数时清空 |
| 本机真人和电脑同时行动 | 选真人。按实测向量验证，不指定哈希表顺序 |
| 无本回合士兵、有编号但无归属 | 保留旧文本，置为只读，不取函数文本 |

〔观测〕共 9 组合成记录。用 `NewConnection` 等事件制造有本机玩家的输入，检查的是接收这些事件后的分支，不能推出普通录像会记录这些事件。另有 79 份多候选、1 份单候选对照 `1782640836`、1 份断线对照 `1783413343`。断线样本虽有两种函数，首个检查点已断开，保留原文、未进棋盘、没有任何输入管理器调用。其他每份核对 7 帧。原版与开发版各记录 6,062 个入口调用。对每一帧先核对向量成员，再按各端真实遍历顺序检查选择、取文 ID 和借用。第七帧核对显示原文的 SHA-256。没有要求跨进程取同一玩家。

〔观测〕玩家版另测 9 组合成和 5 份冻结样本，只比较界面和候选文本，原版侧有 818 次调用。第 169 节的 401 份入口检查另行覆盖两种构建。上一次编辑的回合号会跨局保留，见第 105 节。

**复跑**（仅回环网络，开发版需带调试符号）

```bash
P=.reference/venv/bin/python
"$P" re/tools/function_turn_scene.py --check --trace-debug --multiple
"$P" re/tools/function_turn_scene.py --check --client .gw2-build/client
```

## 171. 房主处理上行请求的顺序与借用

〔观测〕Linux 2.0.60 在 `0x3dee00..0x3e2824` 分派连接号、事件、回复流、队列与容器弱引用。上行有 25 种专用处理和 49 种默认诊断。原版的 `is_leader`（`0x3e5910`）共享借用玩家表，按最小连接号认定房主，空表没有房主。更新函数、提交、三种外观、名字和段位这七臂按玩家的所属连接检查，读取归属要求玩家表可以独占借用。

### 171.1. 区分分派探针与完整房主

〔观测〕[分派探针](../fixtures/client_remote_dispatch_truth.jsonl)保留 16 个房主判断、109 个专用请求、49 个默认和 3 个 `GameInfo` 编码变体。该探针可指定管理器返回值。`new_player_ok_non_setup` 和 `new_bot_leader_ok_non_setup` 强制创建成功，适合观察分派器在此条件下会做什么。用 `0x4500c0` 装配真实 20 个管理器，保持 `WaitingForFunctions` 时，`0x4739c0` 对这两组返回空，ID 游标停在 301、302，既不增兵也不发 `BotAdded`。另两组容量拒绝用十人满房触发。

〔观测〕[完整房主记录](../fixtures/client_delivery_truth.jsonl)复用 109 组输入，再加 4 组等待发射的正反例。请求经过原版编解码器。玩家与士兵信息经过下行分派器，房间阶段、等待表和时钟按用例设置，封禁通过两个内存连接和房主自己的 `BanConnectionRequest` 登记。保留管理器真实副作用，在事件泵消费前读到 72 条就绪、15 条暂存事件，另有 18 次日志调用。样本中成功加机器人共十条，玩家、队伍和颜色共三条，两个士兵各有士兵、队伍和特效三条，最后才是 `BotAdded`。开启缓冲则整组暂存。

〔逐位〕三个 `TickRequest` 在 `0x3deea7` 调用写流。0 和 12345 的两字节大端长度及 JSON 正文逐字节对齐。第三次传入 999，模拟底层写失败，双方均只尝试一次，无成功字节且不入队。〔观测〕单独设置的回合中，连接 20 为所属玩家 102 更新 `x+2` 后发出士兵 302 的 `FunctionInfo`，单独提交则发出 `FunctionFire(302)` 并留下 301。相同请求换成连接 10 后只有日志。

### 171.2. 同一张表的多次访问

〔观测〕针对 102 组请求的 149 个直接依赖，分别模拟缺失、已有共享借用和已有独占借用，共 447 次。每次重建房主，缺失只影响分派所查的槽，借用施加于实际管理器。下表只列与旧实现或隔离探针不同的路径。

| 路径 | 原版行为 | `dbd21a39` 与完整房主的差异数 |
|---|---|---:|
| 请求时钟 | `0x3dee6d` 查表，`0x3dee83` 要求无借用，写流时已释放 | 6 |
| 七种玩家归属检查 | 27 个玩家表依赖要求独占，后续调用时已释放 | 54 |
| 不兼容主版本 | `0x3df8b4` 先查封禁表，版本不对时不借用。兼容时才经 `0x3e126d` 调 `0x44e820` | 6 |
| 房主新增机器人成功，缓冲关或开 | 先共享借用判断房主，创建时又写入同一张表。隔离探针跳过第二次借用 | 0 |

〔观测〕旧实现上述 66 处均在缺槽或借用冲突时触发。无冲突时 113 组对外结果已相符。复原端移除了上行 `ClientRemoteHost` 转发层，入口直接取管理器。首个玩家和两个初始士兵共享一次状态管理器查找，按顺序分别借用。外观先写玩家，释放图形管理器借用，再借士兵表。遍历时保持共享借用，沿用同一个图形管理器逐兵写入。双方各按自己的哈希表顺序核对，再按 ID 比完整载荷。

〔观测〕调试构建对 113 次真实分派独立记录 272 次调用，其中 155 次模块查找。对比所选调用的管理器借用、ID、函数文本和回包 tick。`request_fire_function`（`0x4754c0`）在满足条件时于 `0x47552c` 直接转入求解。现在检查状态和事件，去掉了为记录触发次数而加的布尔返回。〔未知〕寄存器残值不能单独证明原 Rust 签名。缺失模块、借用冲突、固定随机输入与失败流都是人为设置，未在普通玩家对局中观察到这 66 项差异。

**复跑**（仓库根目录，跟踪只启动本仓库的调试测试进程）

```bash
P=.reference/venv/bin/python
for t in client_remote_dispatch_oracle client_delivery_oracle client_delivery_trace remote_dispatch_audit remote_output_oracle remote_platforms function_request_oracle server_connection_oracle; do
    "$P" "re/tools/$t.py" --check || exit 1
done
cargo test --offline --test client_remote_dispatch_truth --test gsm_c2s_e2e_truth --test function_request_truth
```

## 172. 握手时查询封禁地址

〔观测〕Linux 的上行入口 `0x3dee00` 在 `0x3df8b4` 取第 2 槽，`0x3e126d` 调 `GraphwarBanList::is_connection_banned`（`0x44e820..0x44e8e8`）。它先按连接号查当前地址。查不到时返回假。查到时即使封禁集合为空，也在 `0x44e8e3` 尾跳 `0x43de50`，空集短路在后者内部。复原端删去调用方重复的空集判断，原来的布尔结果不变。此处纠正了指纹和区域推断，见 [C-24](CONFLICTS.md)。

〔观测〕Android `0x408460` 和 macOS 2.0.60 两架构 `0x169c10 / 0x642e8` 保留方法名。Windows 握手在 RVA `0x199c12` 直接调用集合查询。探针依照 RVA `0x1976ca` 把队列对象本身传入 R9，旧探针多传一层槽地址，之前的拒绝路径未消费队列。现在同时检查事件内容、入队数和借用归零。Mac 2.0.53、54、57 两架构只对照静态边和符号。

〔观测〕Linux 原版从 `0x4500c0` 构造服务端，用内存监听器依次接入 24 条连接。在六个时点分别将两张原表及其桶内容重定位到 Linux、Windows、Android 和 Mac 双架构的 2.0.60 映像。每个映像用自己的模块容器、解码器和上行入口发起 28 次版本匹配的握手。四份另有独立查询入口的映像也直接调用该方法。

| 原表时点 | 映射数 | 被封地址数 | 每份映像中拒绝数 |
|---|---:|---:|---:|
| 无连接 | 0 | 0 | 0 |
| 接入 | 24 | 0 | 0 |
| 对 42–58 依次请求封禁 | 24 | 17 | 19 |
| 再请求封禁与房主 41 同址的 64 | 24 | 17 | 19 |
| 移除 42 | 23 | 17 | 18 |
| 清空名单 | 23 | 0 | 0 |

〔逐位〕每份映像 168 次入队，56 次拒绝的 21 字节理由均为 `You have been kicked.`。对照[六组原表和拒绝列表](../fixtures/ban_lookup_truth.jsonl)。〔观测〕61 与 42 共用 IPv6，62 与 43 共用 IPv4。移除 42 后 61 仍被拒。63 使用映射 IPv6 `::ffff:192.0.2.3`，与 43 的 IPv4 区分。〔未知〕实际双栈套接字如何提供地址取决于接入环境。本实验止于入队，不能由未知连接号在此步未被拒绝推论其能进房。

〔观测〕`0x43de50` 是地址集合的 `contains_key`。`0x43de6c` 与插入、扩容的三处调用共用库特化 `0x47e180`。Linux 记录到插入点 `0x43f568` 17 次、扩容点 `0x48cc31` 24 次，`0x48cdbd` 只核到静态调用。相对 `5ad58ae6` 全局表只改变上述游戏入口与两条库记录。[§146](#146-wave-f-机器证据复核历史勘误与台账校验器) 的 248 个历史起点保持不动，本节登记后按地址分为 244 条启发式候选、1 条已复核入表的库特化与 3 条已登记游戏入口。后续两条轨迹收集器的归类见 [§212](#212-轨迹编号的筛选与顺序)。新增的 `0x44e820` 原先在这 248 条之外。登记表的 132 条中 129 条有 Android 配对，另 3 条仅登记 Linux。与 Android 132 个无行号源码组分列。

```bash
P=.reference/venv/bin/python
$P re/tools/ban_lookup_oracle.py --check
$P re/tools/remote_platforms.py --check
$P re/tools/global_triage.py --check-entries
$P re/tools/check_evidence_ledgers.py --check
$P re/tools/test_check_evidence_ledgers.py
cargo test --offline --test server_connection_truth ban_lookup
```

## 173. 房主停止时收集玩家与排空事件

〔观测〕[线程时钟](#38-服务端线程与时钟)的九组输入中，停服时最多有一名玩家。[本组](../fixtures/server_shutdown_truth.jsonl)从同一个 Linux `0x4500c0` 入口装配 20 个管理器，驱动零、一、两条内存连接。先握手，每拍只让一条流提交建人请求，最后一拍落在计数 300，同批发送 `stop`、`name_A`。使用原版的协议编解码、命令处理、队列、订阅和关服逻辑，外部时钟、通道与流用脚本提供输入。

| 原版位置 | 借用与事件 |
|---|---|
| `0x45275a → 0x45278e` | 取状态管理器，独占借用后经 `0x9bbd00` 调 `remove_all_players`。 |
| `0x4737bb → 0x46d8c0` | 由状态管理器内部的弱引用取玩家表。 |
| `0x473832 → 0x3bea40` | 共享借用计数为 1，按键迭代顺序收集全部玩家编号。返回后释放借用，保留管理器强引用。 |
| `0x4738a4 → 0x4738d4` | 先将编号写入待移除表，再发送 `EntityRemoved`。发布时玩家表借用为 0，队列和状态管理器均为独占借用。 |
| `0x452794 → 0x45279b → 0x4527a1` | 释放状态管理器借用，强引用仍为 2。最后一次派发从尚未处理的 `GameNameInfo("A")` 开始，先前入队的玩家移除都排在递归产生的事件之前。 |

〔观测〕15 组共 74 名玩家、474 条停服事件。单连接请求 11、12、16 人时均登记 10 人。最后一名玩家被移除的连接会收到一条本地 `ConnectionRemoved`。未登记玩家的连接不产生此事件。本组未见 `ClearBansRequest`，不能据此推断正常运行中房主断线的行为。控制组预置一个已有玩家编号与 `u32::MAX`，原版再次追加已有编号。队列排空后仅余 `u32::MAX`。

〔观测〕另测 5 个边界。空弱引用及玩家表已被独占借用分别触发 `0x473942 / 0x47394f`，共享借用照常推进。队列被共享借用且没有玩家时正常返回，有一名玩家时已写入编号，随后触发 `0x473933`。只记录走到的 panic 调用点。

〔观测〕`289527e2` 的复原代码在相同测试中已能给出相符的事件，但由外层查表，74 次发布均多占一次玩家表共享借用。15 次最终派发时状态管理器的强引用数均少 1。现由方法内部查表和收集，不再返回一份额外的事件标签数组。调试测试在本轮选定的 164 个调用点复查引用、借用和列表长度，玩家管理器指针自收集时可观测。先分别按各进程实际键序核对玩家移除前缀，递归后缀比较完整载荷和重数，并逐个核对实体移除先于移出队伍。〔未知〕不同哈希种子下互不依赖的回调全序以及原始 Rust 的局部变量写法。

```bash
P=.reference/venv/bin/python
for t in server_shutdown_oracle server_loop_oracle turn_initialization_oracle server_shutdown_trace; do
    "$P" "re/tools/$t.py" --check || exit 1
done
cargo test --offline --lib remove_all_players
cargo test --offline --test server_shutdown_truth --test server_loop_truth
```

## 174. 战役房名与服务线程的启动闭包

〔观测〕[启动本机服务端](#51-本机服务端与房间广播)时，Linux 2.0.60 的 `0x44f990` 在 `0x44fe9e` 调用 `0x43a460`。`0x43a6e7..0x43a71e` 从栈参数取指针，连续搬运四块各 16 字节和末尾 8 字节。与[服务线程](#38-服务端线程与时钟)合看，启动实参含通道、共享房间、端口和单连接开关。服务端在 `0x4500c0` 的装配阶段已有 `Graphwar Game` 这个默认房名。后端在本机玩家就绪后才发关卡键（`0x5147b0`）。

〔观测〕从主菜单逐个进入 `level_0` 至 `level_20`，进入对局后立即经确认框退出。使用独立存档，新生成的回放只有一份。将其中的 `GameNameInfo.game_name` 按到达次序与回放列表首行的 `GameName` 对照，`N` 代表关卡号。

| 实现 | 第一次 | 第二、三次 | 列表标题 |
|---|---|---|---|
| Linux 2.0.60 原版，21 关 | Graphwar Game | Level N | Level N |
| `78bde203`，21 关 | Level N | Level N | Level N |
| 撤去根节点启动前的预命名，开发版和玩家版各 21 关 | Graphwar Game | Level N | Level N |

〔观测〕另查 401 份冻结回放，205 份至少有一条房名以 `Level ` 开头，全部满足原版这一序列，覆盖 21 个标题。仅凭标题无法证明房间的运行模式。复原端现在由 `CampaignSetup::prepare_player` 设置关卡名。列表使用最后的标题，单查界面会漏掉首条差异。这里比较的是房名和可见性，没有比较整局字节或随机地图。

〔观测〕另用带调试信息的 Linux 本机库，按实际生成的 `start_on` 闭包符号定位 DWARF 类型，逐个读取七个通道组成员偏移以及 `run` 捕获。`78bde203` 普通启动占 176 字节，内含 104 字节的测试配置。修订后普通启动占 72 字节，开发版显式配置入口仍占 176 字节。玩家版只见前者。〔未知〕原始 Rust 闭包写法以及其他编译器对零尺寸成员的安排。

在只启用回环的隔离环境中复跑。前两条使用已部署的开发库，第三条指向已准备好的玩家项目。带调试信息的玩家库单独读取，无需替换已部署的开发库。按旧库检查时，将相应命令的 `--check` 改为 `--baseline`。

```bash
P=.reference/venv/bin/python
"$P" re/tools/server_spawn_capture.py --check
"$P" re/tools/campaign_recordings.py --check
"$P" re/tools/campaign_recordings.py --check --client .gw2-build/client
cargo build --offline -p gw2-rebuild --lib --features gdext-bindings,player-build
"$P" re/tools/server_spawn_capture.py --check --player --lib "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so"
```

## 175. 普通房间的命令释放与房间信息访问

〔观测〕[线程入口](#174-战役房名与服务线程的启动闭包)改为只捕获通道组后，`dae9af53` 仍在工作线程创建默认测试配置。它在全部管理器装配完毕后又取一次游戏状态、写一次默认房名，并把每条命令放进 `Vec<String>`。普通房间不使用返回的统计，却要等退出才释放这些字符串，绑定失败时也会锁房间来复制退出快照。

〔观测〕原版 Linux 2.0.60 的 `0x438830 → 0x4500c0` 实际消费预置的七条命令。顺序为 `unknown`、`name_最初`、`reset_modes`、`level_0`、`stop`、`name_after`、`tail`。没有接入客户端。跟踪 `0x451c95 → 0x3faf60` 的返回槽、每次 `0x452464` 的析构和底层 `free` 的实参，七个非空字符串都在下一次取命令前释放。`0x451ccf` 清除运行位后继续取命令。最后的房名是 `after`。

〔观测〕`0x46aa50` 和 `0x46be70` 分别取时钟与游戏状态，`0x3d3630` 排空队列。房间信息锁在捕获的 `Arc` 起点后 16 字节，写入见 `0x44eba6` 和 `0x44ece9`。只计进入临界区的次数。成功样本在最后处理事件时有十次更新，结束后没有为读取快照而再次加锁。原版绑定错误样本在 `0x452a1c` 上报失败，从未进入这把锁。模拟器接管线程边界、监听、系统时钟、TLS、随机源和日志输出。复原端使用本机测试进程与隔离网络下实际 TCP 绑定。

| Linux x86-64 工作线程 | 取时钟前额外取状态 | 成功时返回前已释放的命令 | 成功时房间锁次数 | 端口占用时房间锁次数 |
|---|---:|---:|---:|---:|
| 原版 | 0 | 7 | 10 | 0 |
| `dae9af53` 默认配置 | 1 | 0 | 11 | 1 |
| 去掉隐式统计的普通入口，开发和玩家特性 | 0 | 7 | 10 | 0 |

〔观测〕成功路径共比较 42 次操作的先后顺序，含最后一次空队列返回。玩家特性在带调试信息的测试程序中重复 3 次。另对发布库的编译输入做检查。§167、§171 两侧事件分派改用真正的管理器后，`remote.rs` 只供离线观测，Linux 玩家库的 `re/scaffold/` 输入从 Wave N 的 19 份降至 18 份。再隔离 `server_clock.rs` 和 `server_scope.rs` 后为 16 份。独立对局模拟器已移至 `re/scaffold/serve_match.rs`，不进入玩家库。直接运行原版线程或复原端普通线程均不依赖虚拟时钟配置。〔未知〕操作系统各次分配的地址、总内存和线程调度。控制发送端全部断开时的差异仍见[本机服务端](#51-本机服务端与房间广播)。

在只启用回环的隔离网络中执行。`--check` 默认编译普通测试程序。可另传 `--binary` 指向用 `--no-default-features --features player-build` 编出的相同测试程序。`--baseline` 接受链接旧库的测试程序，旧签名需在传参时加上 `Default::default()` 作为首个参数。

```bash
P=.reference/venv/bin/python
"$P" re/tools/server_worker_trace.py --check
"$P" re/tools/server_spawn_capture.py --check
"$P" re/tools/server_shutdown_trace.py --check
cargo test --offline --test server_worker_truth --test server_loop_truth --test server_lifetime_truth
python3 re/tools/check_player_build_isolation.py --check
```

## 176. 粒子绘制的调用顺序与三角剖分

〔观测〕Linux 2.0.60 的 `EffectDrawer::draw` 从 `0x4e1520` 开始。`0x4e1695` 取得后端，缺客户端时在读尺寸前返回。连接时依次经过 `0x4e16fe`（尺寸）、`0x4e1721`（队伍视角）、`0x4e17c0`（设置变换）和 `0x4e17f7`（查当前时钟）。圆、三角形、线各取 `0x4e1a23/0x4e1d8f/0x4e2104`，时钟和后端的共享借用分别在 `0x4e2351/0x4e237f` 释放。空表、断开及七种相位参数见 §35。

〔观测〕[场景对照](../tools/effect_scene.py)在隔离用户目录中用一个爆炸事件进入播放画面。只在绘制期间替换七个粒子的位置和相位，隐藏其余粒子及后续帧中的整组，返回前恢复。跟踪一次读尺寸、取视角、设变换和查钟，五个三角形、一个圆、一条线及返回，共 12 处。共享借用计数直接读 `Rc<RefCell<_>>` 内存。

| 库 | 变换与查钟 | 提交七个图元时的后端、时钟借用 | 返回 |
|---|---|---|---|
| Linux 原版 | 先变换 | 1、1 | 0、0 |
| `8f4172ce` 开发版 | 先查钟，整帧收集后才变换 | 0、0 | 0、0 |
| 本次开发版和启用 `player-build` 的带符号调试库 | 先变换 | 1、1 | 0、0 |

〔逐位〕同一 Godot 4.7.2 Linux 引擎下，五次 `canvas_item_add_polygon` 的 30 个坐标位型逐项相同。第 2、3 个三角形的输入分别重现旧开发版第一关实际命中后捕获的两组 `f32` 坐标。脚本从这些坐标构造一个可行的 `f64` 中心和偏移，未还原该局随机流。

〔观测〕两库都仅在这两组进入 Godot `0x3ba2c28` 的错误分支。引擎调用链 `0x3ba2880 → 0x4ca3650 → 0x4423450`，在 `0x442349c..0x44234b9` 用单精度累加各边的叉积。直接向 `Geometry2D.triangulate_polygon` 传入同一位型，再试每个顶点减去尖端坐标。表中面积用引擎运算顺序复算，索引数来自引擎。

| 输入 | 原坐标有向面积 | 平移后有向面积 | 索引数 |
|---|---:|---:|---|
| 第 2 个 | −1.52587890625e−5 | +5.661509931087494e−6 | 0 → 3 |
| 第 3 个 | 0 | +6.339512765407562e−6 | 0 → 3 |

〔推断〕近共线三角形在远离原点时，单精度消去误差会影响绕向判断。平移仅用于实验，运行时保持原版坐标。〔未知〕其余多边形诊断是否同源、各渲染器实际像素和自然发生率。

〔观测〕另做退出检查。第一关重开后仅等 0 到 6 帧即释放场景，收尾帧率上限调至 240。固定等 0、1 或 5 帧的六组试验中，两端的详细日志都出现过 `AudioStreamMP3` 与 `AudioStreamPlaybackMP3`，对应 `pop.mp3` 或 `unpop.mp3`。原先偶发的退出提示没有对象名，不能回填。回放、战役和本探针共用 §125.1 的检查，退出前须看到五个流离开缓存及已捕获的生成器播放实例释放，超过 1.5 秒仍失败。此项只改测试的退出条件。

`effect_scene.py` 需要带符号的本机构建，指令地址按脚本固定的 Linux 引擎和原版散列校验。`--baseline --client <旧项目目录>` 可核对保留的旧调试库。

```bash
P=.reference/venv/bin/python
"$P" re/tools/effect_draw_oracle.py --check
"$P" re/tools/effect_drawer_oracle.py --check
cargo test --offline --test effect_draw_truth
unshare --user --map-root-user --net bash -ec '
  ip link set lo up
  P=.reference/venv/bin/python
  "$P" re/tools/effect_scene.py --check
  for c in client .gw2-build/client; do
    "$P" re/tools/replay_scene.py --check --check-life --check-lines --client "$c"
    "$P" re/tools/campaign_scene.py --check --client "$c"
  done
'
```

## 177. 动态棋盘的根节点与粒子步进

〔观测〕[查找失败对照](../tools/drawer_callbacks.py)让 Linux 2.0.60 的类型查找 `0x3ab590` 返回空，在 `0x9ba870` 所指的错误处理入口读取实际 `panic::Location`。实体层和特效层的三个入口都要求能找到根节点。棋盘有单独的[缺根检查](../tools/plane_oracle.py)，其 `process` 只有在有待更新区域时才执行查找。

| 源文件 | `ready` | `process` | `draw` |
|---|---|---|---|
| `effect_drawer.rs` | `0x4e25b0 → 479:129` | `0x4e2f80 → 509:133` | `0x4e1520 → 530:125` |
| `entity_drawer.rs` | `0x4b4130 → 532:129` | `0x4b4b60 → 587:133` | `0x4b2890 → 606:133` |
| `graphwar_plane.rs` | `0x4b7a70 → 218:129` | `0x4b83f0 → 254:133` | `0x4b5df0 → 274:129` |

〔观测〕回放 `1782640359` 载入前动态添加两块 `owner == null` 的棋盘，分别挂在主场景内、与主场景同级的分支中。原版三块棋盘均能显示皮肤、脸、帽子和靶子，切换检查点后都仅隐藏靶子。比较每块棋盘的贴图名和自身可见性，忽略哈希表顺序。`945e5a45` 开发版和玩家版两块新增棋盘都缺全部四层。移除场景所有者与祖先过滤后，两版均通过[对照](../tools/replay_scene.py)。开发版仍允许没有游戏根节点的独立控件测试。

〔逐位〕[清场测试](../tools/plane_state_oracle.py)在 Linux `0x4bded0` 和 Android `0x4c3408` 连续两次清场。五种输入的 20 行中，特效层头 48 字节和偏移 96 起的检查范围均保留，待处理向量仍为 `[91, 2, 91, 0xffffffff]`。〔观测〕清场重建的是活跃组表。`client/tools/drawer_subscriptions_check.gd` 同时检查了带待处理编号回退的情形。

〔观测〕[原版步进](../tools/effect_drawer_oracle.py)的 75 步中，`0x4e2a30` 先检查缓存的障碍表和时钟是否都在，再依次借用。故意置空时钟并把障碍表标为已独占时正常跳过。在 `0x4e2b63` 的 47 次调用中，两者共享计数均为 1，障碍表地址和刻数均对应缓存，其中 2 次发生于更换客户端后、刷新缓存前。另 15 次步进来自建组时追赶进度。`0x4e35ec` 的 28 次重绘请求都持有后端共享借用，含 4 次无客户端的调用。到 `0x4e3600` 均已释放。

〔观测〕Linux `0x9bb290 → 0x750180` 取得线程随机源。以爆炸为例，`0x4ea770/0x4ea7ae` 分别取得句柄，`0x4ea77d/0x4ea7bb` 各取一个随机字，`0x4ea7a0/0x4ea7de` 各释放一次。固定输入下 15 次构造共 3,296 个随机字，每次取句柄前引用数 8、读字时 9，每步结束回到 8。8 是模拟器夹具设定的基数。

〔观测〕[实机调用对照](../tools/effect_process_scene.py)在单个回放中依次加入爆炸、死亡、火花、灰烬。原版及本次两种带符号构建的构造函数分别取得 160、192、384、192 次线程随机源，当前帧其余处理没有再取。`945e5a45` 开发版每帧取得一次，构造时均复用。旧版在请求重绘和逐组步进时分别提前释放了后端与时钟。新检查核对重绘时和每帧结束时的后端借用、步进时的障碍表与时钟借用、障碍表地址和传入的刻数。实际步进次数随帧调度变化，未把总数写成常量。〔未知〕未受控对局的随机数序列。

```bash
P=.reference/venv/bin/python
for x in drawer_callbacks plane_oracle plane_state_oracle effect_drawer_oracle; do "$P" "re/tools/$x.py" --check; done
cargo test --offline --test effect_drawer_truth
unshare --user --map-root-user --net bash -ec '
  ip link set lo up
  P=.reference/venv/bin/python
  "$P" re/tools/effect_process_scene.py --check
  for c in client .gw2-build/client; do
    "$P" re/tools/replay_scene.py --check --check-roots --client "$c"
  done
'
```

## 178. 开房失败后重试

〔观测〕在 Linux 2.0.60 的大厅与战役首关各选一个临时 TCP 端口。先用 Godot 的 `TCPServer` 占住 `[::]:port`，点击创建或开始，保持原页面。释放端口再点同一个按钮，进入准备页或对局，最后退出。使用同一 Godot 4.7.2 和独立空存档，网络仅回环。以下每行记一次槽位变化，数值是占用情况。

| 帧末 | 服务端 | 客户端 | 大厅测试 | 战役测试 |
|---|---:|---:|---|---|
| 首次点击前 | 0 | 0 | LanLobby | Campaign 与 JoinLevelPopUp |
| 占用端口时 | 1 | 0 | LanLobby | Campaign 与 JoinLevelPopUp |
| 释放后重试 | 1 | 1 | GameSetup | PlayScreen |
| 退出后 | 0 | 0 | LanLobby | Campaign |

〔观测〕根节点 `0x3a5760` 通过 `+0x1668` 持有后端。每次点击都先 `start_server`（`0x5148a0`），再 `start_client_to_local_server`（`0x515590`）。战役两次都接着调用 `setup_level`（`0x5147b0`），首次在 `0x5147b6` 检查到客户端空槽而返回。三种调用的后端借用计数进出均为 −1，帧末释放。只在进入新局时观察到一次 `0x4bded0` 清场，退出时依次 `stop_client`（`0x5147f0`）、`stop_server`（`0x514860`）。两条路径都未观察到 `0x3d9e40` 禁用回放按钮。握手和首帧清场的相对时间取决于调度，脚本分别比对帧末变化和方法顺序。

〔观测〕无服务端时本地连接直接返回。已有服务端但取不到端口时，绑定错误之后还有 `src/graphwar_backend.rs:142 - Server failed to start, cannot connect client.`。保留服务端槽供下一次启动替换，缓存端口仍为空。[§233](#233-本机服务端重启与关房) 增补了绑定失败、本机连接失败及关房三行日志的输出流、时间戳与先后顺序检查。开发接口 `live_server_active` 仅报告槽位占用，实际监听另查端口和握手。订阅与请求顺序见 §33，返回大厅的广播见 §163。

〔观测〕用 `44697d4e` 的开发库作反例，两次点击前都多出断开客户端、停服和清场，首次失败后又停服一次，丢失表中第二行。改后直接按按钮调用后端。开发库以 rustc 1.96.0、1.99.1 分别构建，均通过两组调用和页面检查。去符号玩家包只比较页面和错误日志。另以指定非零端口运行 `server_lifetime_check.gd`，31 项通过。

〔观测〕原库 `.comment` 标记 `rustc 1.96.0 (ac68faa20 2026-05-25)`。后端服务端槽（`+0x60`）的空值首字在原库和 1.96.0 开发库均为 `4`，在 1.99.1 开发库为 `0xfffffffe`。两个开发库源码相同。测试先取本次启动的空值，再比较占用情况。〔未知〕其他编译器与目标平台的编码。对象总尺寸相同不能证明字段编码相同。

在仅有回环接口的网络命名空间内从仓库根目录运行。可用 `--trace-debug --client <目录>` 指定另一套带 DWARF 的开发库对应的完整客户端。

```bash
P=.reference/venv/bin/python
"$P" re/tools/host_retry_scene.py --check --trace-debug
"$P" re/tools/host_retry_scene.py --check --client .gw2-build/client
"$P" re/tools/backend_subscription_oracle.py --check
"$P" re/tools/server_lifetime_oracle.py --check
"$P" re/tools/lan_return.py --check
```

## 179. 断开事件与战役关卡提交

〔观测〕[等待玩家](#73-等待玩家与归属表查询)的入口来自 `GraphwarBackend::setup_level`（Linux `0x5147b0`）。在 `0x517122` 读到归属玩家向量长度，`0x517152..0x517155` 非零才走正常返回路径。没有连接号或向量为空时，`0x517189` 处理一帧，`0x517192` 请求睡眠 1 ms，随后释放连接管理器的强引用并回到 `0x517020`。调用方 `0x5147dc..0x5147ea` 把关卡键交给服务端入口 `0x44f1f0`。这段代码既不检查对局的 `Disconnected` 状态，也不检查断开原因。

〔观测〕[新增的九组输入](../fixtures/client_wait_disconnect.jsonl)从后端入口执行原版 Linux 机器码。使用独立客户端，替代线程调度、系统套接字和时钟。首帧起每次睡眠推进 1 ms。连接号 92，本连接的玩家 100，另一连接的玩家 101。每行依次记录 `[sleep, tick, has_id, id, player_count, transport_state, game_state, reason]`，采样值变化时记录。

| 输入 | 睡眠次数 | 原版结果 |
|---|---:|---|
| 连接线程报告失败 | 100 | 观察截止，未提交 |
| 未收到连接号就读到 EOF | 100 | 观察截止，未提交 |
| 收到连接号后读到 EOF | 100 | 观察截止，未提交 |
| 收到移除消息，无玩家或只有其他连接的玩家 | 各 100 | 观察截止，未提交 |
| 同刻先玩家再移除，或先移除再玩家 | 各 18 | 提交 `level_1`，保留 `leave` |
| 先移除，第三刻收到两名玩家 | 51 | 提交 `level_1`，保留 `拒绝` |
| 移除原因为空字符串，第五刻收到本连接玩家 | 85 | 提交 `level_1`，保留空字符串 |

〔观测〕这里的提交只表示进入服务端设置函数，使用无发送通道的服务端，未据此判断关卡能否实际开局。测试 `server_lifetime_truth` 另用真实 Rust 通道确认移除后玩家迟到时恰好发送一次。`client_connection_truth` 逐次核对九组等待快照，只有五组截止样本在末次比对完毕后补入测试玩家，使测试循环退出。原机模拟在该点直接停止，100 不是原版超时常量。

〔观测〕`b4d66fc1` 的根节点和独立 `LiveGameClient` 在处理前后都可能以断开信息终止等待。本机回环对照中，后者遇到上表四组带玩家的移除消息均提前返回失败，修正后四组与正常握手均返回成功。普通建房占用端口的分支没有安装客户端，不进入等待，见[开房失败后重试](#178-开房失败后重试)。

〔未知〕本机已监听但握手后始终没有归属玩家时，完整应用是否另有路径结束等待。当前循环没有超时，异常情况下界面可能持续等待。未在官方服务器或其他系统的真实客户端上制造断连。macOS 四版双架构及 Android 的交叉检查仍限于 §73 的 12 组受控等待。

```bash
P=.reference/venv/bin/python
"$P" re/tools/client_wait_oracle.py --history --check
"$P" re/tools/owner_queries.py --check
"$P" re/tools/client_connection_oracle.py --check
cargo test --offline --test client_connection_truth disconnects_do_not_decide
cargo test --offline --test server_lifetime_truth backend_queues_the_level
```

## 180. 后端单帧与房间字段的借用范围

〔观测〕Linux `0x515dc0` 和 Android `0x407ef0` 分别执行客户端、回放、LAN、服务端、Setup、端口、Broker 七个开关的 128 种组合。每端的 340 次访问顺序相同，见 `fixtures/backend_frames.jsonl`。用脚本控制回放、客户端和 Broker 回调，预置服务端的端口缓存。模块表、端口查询、LAN 房间写入和轮询均走原版，时钟与网络由探针接管。Linux 先以 `0x9bac98 → 0x3c2530` 校验重定位。

| Linux 调用或读取位置 | 条件与次序 |
|---|---|
| `0x515df0 / 0x515df8` | 回放还需有客户端才推进，共 32 次。客户端独立推进 64 次。 |
| `0x515e5d / 0x515e81` | LAN、服务端和客户端齐备才查状态，共 16 次。用客户端刚更新的值。 |
| `0x515eae / 0x515ee8 / 0x515f2c` | 仅 Setup 继续查模式、回合、玩家。每次独立借用模块表，返回后释放。 |
| `0x515f56–0x515fc6 / 0x515ffb / 0x516006` | 复制房名时独占状态管理器，释放后读锁标志与人数。ARM 在 `0x408074` 提前读长度，`0x40809c` 取非空字符串指针时两端计数均为 −1。 |
| `0x51600d → 0x44f2b0` | 查询端口 8 次，模块表和四个管理器均已释放。 |
| `0x51604e–0x516081 / 0x5160d5` | 取得端口才读坐标系、函数模式、回合模式、时限。`0x462c10` 期间仅回合管理器为 +1。写入房间的 4 次调用均无上述借用。 |
| `0x51614e / 0x516177` | 只要各自存在就依次轮询 LAN 和 Broker，各 64 次。未更新房间也可广播上一次内容。 |

〔观测〕`44503b01` 虽能匹配已有的 12 帧报文，调试库在 46 个可比位置有 38 处仍持有多余借用或借用类型不同。按上述范围收紧后，同一批 46 处和开关组合中可拦截的 312 处均符合预期。组合中另有 28 次直接读字段，含房名长度、锁各 8 次及坐标系、函数模式、时限各 4 次，未单独拦截复原端指令。调试库进状态与人数访问器时还持有共享借用，原版优化后可检查冲突并直接读取，未写回 +1。`process` 以两个静态分派的闭包传入回放和客户端更新，已去掉运行时步骤表与动态宿主。〔未知〕原始 Rust 的确切参数和局部变量写法。

〔逐位〕另用 `backend_lan_truth.jsonl` 的连续 12 帧在 IPv6 回环核对原版有发送的 8 帧报文，字节相同。此项不验证公网目录或跨设备可达性。

```bash
P=.reference/venv/bin/python
"$P" re/tools/backend_frame_oracle.py --check
"$P" re/tools/backend_lan_oracle.py --check
cargo test --offline --test graphwar_backend --test backend_lan_truth
"$P" re/tools/backend_frame_trace.py --check
```

## 181. 实际回放按钮与导出次序

〔观测〕Linux `0x3a6d7d → 0x3b0830` 对每条命令立即执行对应动作。`866638e0` 的台账指向未被运行时调用的同名关联函数。真实根节点在另一条路径上先静音和查询剪辑点，处理完命令才创建写入器、隐藏界面与暂停。现在收件循环直接调用 `GraphwarRootNode::process_button_pressed`，复用无引擎测试的分类和分支。已移除延后执行的 12 个操作变体，调试命令的动作记录和返回字典只留在 `re/scaffold/graphwar_root_node_diagnostics.rs`。

〔观测〕`re/tools/replay_export_scene.py` 在独立 Xvfb 和同一 Godot 4.7.2 下运行原版 Linux 扩展及复原库。由回放列表进入，依次触发下表六次按钮。记录按钮进出、关键调用、后端与两个控制器的借用计数，以及根节点的捕获开关、摘要标志和目标 tick。调试库从 DWARF 取偏移。原版按 `+0x15c8 / +0x1702 / +0x16fc` 读取相应字段。修改前六次中五次有差异，改后共 33 处记录相同。

| 操作 | 原版观测 |
|---|---|
| 前进 | `0x3b0c26 → 0x3d68b0` 仅独占后端。 |
| 后退 | `0x3b0b37 → 0x4bded0` 清平面，`0x3b0b6c → 0x3d8fd0` 清文字，释放面板后 `0x3b0baf → 0x3d6bb0` 回退。复原端此前额外执行 `reset_for_match`。 |
| 保存片段 | 新建、隐藏控件、临时静音、暂停、查目标。`0x3b1c5b` 释放后端，`0x3b1c73` 再次独占，`0x3b1cc0` 经 `0x9baa68` 查询 `0x515140`，随后才写 14。 |
| 保存摘要 | 新建时捕获和摘要标志均已为 1，目标仍为 14。`0x3b3c8d → 0x3d6a40` 回到首检查点，清平面、隐藏控件，`0x3b3da7` 写 18。 |
| 终点再次保存片段 | 查不到更晚的剪辑点。仍独占后端，`0x3b42bd / 0x3b42ec / 0x3b431a` 依次丢弃写入器、恢复控件和解除临时静音。未生成第三份视频。 |
| 保存截图 | 隐藏控件时捕获位为 1，摘要位为 0，目标仍为 18。目标值单独存在不表示仍在录制。 |

〔观测〕合成回放在 tick 11、16 进入 `ExecutingResults`，14、18 进入 `WaitingForFunctions`。含视频功能的开发版、玩家版与原版在片段、摘要和截图按钮之后分别隔 4、6、2 帧恢复控件。`ffprobe -count_frames` 读到两份 H.264 的 4 和 89 帧及一张 PNG，均为 768×464。这是解码帧数。三种视口下的编码器跳帧观测和另一份输入的 5、90 帧见[客户端 §97](16-client.md#97-回放视频导出)。未比较整帧像素或要求视口文件逐字节相同。片段与摘要的文件名都按秒生成，一次原版连续导出只留下同秒的一份 MP4。为分别检查两份文件，测试在按摘要前等待秒数变化。此等待不在客户端中。

〔观测〕无编码器的玩家构建单独验证，仅保存截图。视频按钮失败时维持控件可见与原静音状态。这是复原项目的构建选项。〔未知〕原版初始化编码器失败时的完整行为，其他平台的实际导出时序。

〔观测〕`host_buttons.py` 另执行八种后端兜底命令，包括空串、`play_replay`、`show_global` 与 `toggle_chat`。无客户端、未连、已连三组共 24 次均进入 `0x514a10`，没有排入请求。根节点现在也转发这些命令。具体按钮在何处挂载还需看各自的回调。

```bash
P=.reference/venv/bin/python
"$P" re/tools/host_buttons.py --check
"$P" re/tools/replay_capture_oracle.py --check
"$P" re/tools/media_capture_oracle.py --check
"$P" re/tools/video_writer_oracle.py --check
# 以下仅在回环网络命名空间内运行。第二条使用开启 video-codecs 的一键构建。
"$P" re/tools/replay_export_scene.py --check --check-sizes --trace-debug
"$P" re/tools/replay_export_scene.py --check --check-sizes --client .gw2-build/client
# 测试未编入编码器的玩家构建时，在相应客户端路径后加 --no-video。
bash client/tools/media_capture_check.sh
```

## 182. 准备圈的判断顺序与绘制期间的借用

〔观测〕Linux 2.0.60 `EntityDrawer::draw` 在 `0x4b29c5` 判客户端。空槽跳到 `0x4b398f`，不读尺寸。有客户端时，先读尺寸（`0x4b2a3d`），计算队伍视角（`0x4b2a5a → 0x4be6e0`），设置变换（`0x4b2af8`）。计算视角时模块表只在四次查询各自的范围内借用，`0x4be7f1 → 0x463340` 读取当前行动者时已释放模块表。

〔观测〕`0x4b2b28..0x4b2dc3` 逐项取位置、生命、轮次、本地玩家、电脑玩家、士兵、游戏状态、颜色、时钟，每次取得一个就共享借用，`0x4b2e10 → 0x519530` 读取一次带小数的 tick。后端和九个管理器的借用都保留到绘制结束，`0x4b3833..0x4b398f` 逆序释放。

| 每个有位置的 ID | Linux 入口或调用点 |
|---|---|
| 先读生命和行动权，再维护合拢时间 | `0x4b314b / 0x4b3199 / 0x4b31ac`，随后删除（`0x4b321d`）或缺项时插入（`0x4b32dd`）。 |
| 排除已死，查所属玩家和颜色，再排除未轮到的 ID | `0x4b32e2 / 0x4b330b / 0x4b33d4 / 0x4b34c3`。生命缺项仍通过第一道判断，见[准备圈何时开始合拢](16-client.md#871-准备圈何时开始合拢)。 |
| 画三段弧，重查所属玩家，筛选本地真人，画三个箭头 | `0x4b366c / 0x4b36fd / 0x4b378a`，`0x4b37b4 / 0x4b2fc9 / 0x4b2ff1`，`0x4b30b7 / 0x4b30e8 / 0x4b3119`。 |

〔观测〕`entity_ring_oracle.py` 对两种回合模式的各 15 帧检查了 1,692 次借用计数写入，另有两次无客户端返回。〔逐位〕30 行圈、箭头与时刻夹具以及 170 行视角夹具均未变。

〔观测〕`entity_ring_scene.py` 在两个 Godot 进程重放相同的合成事件。107 为本地真人，111 为本地机器人，113 为远端，117 已死，119 存活且未行动。只按位置 ID 配对不同进程的散列表遍历，保留每个 ID 内部及前后公共调用的次序。原版内联查询用散列函数 `0x47dec0` 入口的返回地址区分。`b3b5910d` 同时回合每帧 53 处记录，原版 58 处。旧路径少查五次，先集中收集，再在所有借用释放后画弧。现已改成逐个绘制，离线模型只用于验证。开发版和启用 `player-build` 的调试库各自与原版比较，每种模式各三帧，同时回合 174 处、顺序回合 159 处相同。比较的是调用、ID 和借用计数，未由此判定像素相等。

```bash
P=.reference/venv/bin/python
"$P" re/tools/entity_ring_oracle.py --check
"$P" re/tools/draw_util_oracle.py --check
"$P" re/tools/entity_ring_scene.py --check   # --client 指向含调试符号的项目
"$P" re/tools/replay_scene.py --check --check-roots --check-lines --check-life
```

## 183. 实体刷新入口与名字尺寸读取

〔观测〕Linux `EntityDrawer::process` 从同一根节点分三次取句柄。`0x4b4ca1 / 0x4b4d12 / 0x4b4d63 → 0x4095a0` 对应后端、纹理加载器与对局面板。第一次返回后先释放根节点借用并共享借用后端。取另两个句柄时该借用仍在。`0x4b4db8..0x4b4dc4` 要求后端里有客户端且面板存在，否则直接清理，保留原脏标志。两者齐全才借用加载器和面板，`0x4b4e1f` 读显示名字开关。原版机器码对客户端、面板、脏标志各两值共八种组合均符合此顺序。缺面板是人为构造的边界，未在完整场景观察到。

〔观测〕有位置的实体先走[逐层更新](#159-实体贴图创建与布局的顺序)。创建名字标签时，`0x4ba5ff / 0x4ba647 / 0x4ba68f` 取得士兵、名字和颜色管理器。只有查到所属玩家和名字才实例化。`0x4baa8c` 压入颜色，`0x4baac9` 读宽度，`0x4bab15` 压入字号。无名士兵与无归属的靶子都跳过这三次调用，空串的处理见[阵亡和标签](16-client.md#872-为什么命中当帧贴图消失名字却还在)。

〔观测〕`0x4b5409` 清脏标志，`0x4b5446` 第二次取得位置表，保留两次位置借用和一次生命借用直到检查完三张贴图表与一张标签表。`0x4b54bb..0x4b554e` 逐步释放上述借用以及面板、加载器。`0x4b557b` 请求重绘时仅后端仍被借用，直到 `0x4b55c1` 才释放。

〔观测〕`entity_process_scene.py` 在 Godot 中向原版与复原端提供同一合成回放。六个有位置的对象覆盖三层装扮、阵亡、缺名、靶子与缓存复用。只按 ID 配对位置表及四张缓存表各自的遍历顺序，保留同一对象内部的调用顺序。`263516a6` 开发版四帧有 392 处记录，原版 384 处。差额来自两帧中无名士兵与靶子的四次尺寸读取和每帧额外取一次视角的诊断。另有设置颜色与读取宽度颠倒、重绘前过早释放后端的同数差异。改后开发版、启用 `player-build` 的调试库各与原版匹配四帧 384 处记录，含调用、借用计数和脏标志。〔逐位〕其中压入的 RGBA 分量位型、字号与可见位相同，另有 17 行布局、12 行标签和 15 行精灵夹具未变。

```bash
P=.reference/venv/bin/python
"$P" re/tools/entity_layout_oracle.py --check
"$P" re/tools/entity_sprite_oracle.py --check
"$P" re/tools/entity_process_scene.py --check   # --client 可指定带调试符号的项目
"$P" re/tools/entity_ring_scene.py --check
```

## 184. 对局面板四段刷新与回放按钮

〔观测〕Linux `0x3a6aaf → 0x3dcbb0` 持有面板独占借用与后端共享借用。无客户端直接返回。`play_screen_process_oracle.py` 运行 Linux 2.0.60 函数，在 Godot 调用和条目格式化入口记录实参。在 14 个模块查询点各自把一次返回值置空，全部到 `0x9ba870` 对应的失败入口，位置均为 `src/graphwar_game_client.rs:152:49`。这些是构造的缺依赖测试。

| 阶段 | 原版路径 |
|---|---|
| 计时器 | `0x3dcc92 / 0x3dcce4 / 0x3dcd2c` 查时钟、轮次和截止刻。只有无截止刻才在 `0x3dcefa` 查游戏状态里的回合上限。到期显示 `00:00`，无两种限制时 `0x3dcff9` 写五个空格。 |
| 函数列表 | `0x3dd069 / 0x3dd0be` 重新查时钟与游戏状态。函数事件、状态改变、显示开关改变、到达指定刷新刻均可触发更新。`0x3dd117..0x3dd130` 写上次状态并清两个脏位，保留指定刻。隐藏时只清文本。显示时 `0x3dd15a..0x3dd2a4` 依次取函数、历史、轮次、士兵、模式、名字、颜色，再清文本。 |
| 暂停图标 | `0x3ddcaa` 再取时钟。`0x3ddcdb` 比较时钟分配起点 `+0x40` 的纳秒字段与十亿。相等表示没有冻结时间，使用暂停图标（加载器 `+0x268`），否则使用播放图标（`+0x258`）。只取目标图标，读一次当前图标，实例不同时才设置。 |
| Y 键 | `0x3de2d5` 再取模式。`0x3de329 / 0x3de34c` 二选一读取禁用位。微分方程模式启用，普通模式禁用，状态需改变时才在 `0x3de373` 写入。 |

〔观测〕等待函数时 `0x3dd357` 取当轮士兵，`0x3dd50c` 取原始输入。`0x3dd7b3 → 0x3d9590` 追加时轮次、士兵、函数、名字仍借用，颜色已释放。`0x3dd87e` 后倒序遍历校正历史，`0x3ddaef → 0x3d9590` 追加时只保留历史和名字两份管理器借用。缺名跳过，空名仍写。预定刷新刻到达后的下一次调用仍可刷新。两种函数模式、两个对局阶段、三种计时输入、两种显示状态、两种暂停状态与六种刷新条件共 288 帧，4,752 处记录通过检查。〔逐位〕条目颜色四个分量的位型与两个样本相同，包括缺颜色时的灰色。

〔观测〕`play_screen_scene.py` 用实际回放按钮打开列表、快进两次、关闭、回退、播放和暂停。八个检查点对照计时器、含零宽空格的列表文字、Y 键及图标。最后一个等待刻显示当前原始输入 `x+6`，随后倒序显示 `x+5`、`x+3`。`9a9aa855` 的前六个检查点文字相同，但 24 帧的调用与借用记录全部存在差异，原版 305 处、复原端 276 处。修订后开发库和带 `player-build` 的调试库各自与原版对照，八个检查点共 30 帧 373 处记录相同。正式玩家版另验八个界面状态，不读取内部符号。

〔观测〕原场景使用 `res://play_option.svg`。本地存在导入映射但无 SVG 原文件，直接载入对应 `.ctex` 会拿到不同的实例，首帧多换一次图标。加载器现在先检查引擎缓存。两次切换均只换一次。本节测试时 `pause_option` 尚无 SVG 映射，只核对同名资源。补齐映射后核对了完整路径，见[验证 §190](#190-贴图路径与缓存对象)。

〔观测〕在 `d96f984e`，根节点实际调用 `LivePlayScreenControl::process_live`，已去掉帧快照和控制器状态副本。`GraphwarPlayScreenControl::process` 仍是无引擎模型的同名方法，函数台账的名称落点不能单独说明生产路径。模型用 `PAUSED_TICK_SENTINEL` 表示暂停，含义和原版时钟原始纳秒字段相反，实机路径直接读 `is_paused()`。控制器归属和模型时钟的后续修订见 §186。

```bash
P=.reference/venv/bin/python
"$P" re/tools/play_screen_process_oracle.py --check
"$P" re/tools/play_screen_scene.py --check
"$P" re/tools/play_screen_scene.py --check --client .gw2-build/client --ui-only
```

## 185. 对局面板初始化与控件查找范围

〔观测〕Linux 2.0.60 的 `GraphwarPlayScreenControl::new 0x3dc7f0` 先在 `0x3dc856` 查 `ViewFunctionsLabel` 并于 `0x3dc890` 把 Z 索引设为 10。`0x3dc8b4 → 0x522070` 进入 `Rc::new_cyclic`，在闭包中依次查其余五个节点。对六次类型查询分别返回空值，原版均走 `unwrap_failed`。下表为 `src/graphwar_play_screen_control.rs` 中的行和列。

| 所需类型 | 名称 | 查询位置 | 缺失时的位置 |
|---|---|---|---|
| RichTextLabel | ViewFunctionsLabel | `0x3dc856` | 71, 127 |
| Label | TimerLabel | `0x5221a7` | 79, 90 |
| Button | ViewFunctionButton | `0x52221f` | 81, 107 |
| Button | ShowNames | `0x522285` | 82, 90 |
| Button | PlayPauseButton | `0x5222eb` | 83, 101 |
| Button | YButton | `0x522347` | 84, 84 |

〔观测〕`0x3dc8de → 0x3dc630` 更新查看模式，释放面板独占借用后 `0x3dc8f8 → 0x3dc470` 更新显示名字。两次均借用纹理加载器直到设置和释放临时图标之后。前者在 `0x3dc67d` 用查看模式哈希，后者在 `0x3dc4bd` 用布尔哈希。两表各四种键集合和四种按钮状态组成 64 组，缺键或空表时跳过设置。`0x3dc9a1 / 0x3dca3c` 分别订阅 `function_info_event` 和 `function_fire_event`，每次单独复制弱引用再独占后端，调用时弱计数依次为 3 和 4（含隐式弱引用）。原有两轮换客户端及失效弱引用的十条夹具未改。

〔观测〕`play_mount_scene.py` 在 Godot 4.7.2 中运行正常层级和额外兄弟节点两组。第二组在主场景之前放六个同名异型节点，每个下面再放正确类型。原版和修订后的复原端均选中外层分支中的正确类型。`d96f984e` 只查主场景内部，清掉预填文字，图标设置时已释放加载器，第一次订阅的弱计数也是 4。现在预填文字保留，两次往返切换后图标复位。两次快进分别得到计时 `00:59` 与五个空格、Y 键启用与禁用。开发版和带符号的 `player-build` 在每种层级均与原版对上 14 处调用及借用记录。正式玩家版验证两组各七处界面状态。此轮允许 `view_all_functions` 和 `hide_names` 使用同名 `.ctex`。后续核对完整路径和解码数据，见[验证 §190](#190-贴图路径与缓存对象)。缺件异常只在原版机器码隔离调用中检查。

```bash
P=.reference/venv/bin/python
"$P" re/tools/graphwar_nodes_oracle.py --check
"$P" re/tools/play_subscription_oracle.py --check
"$P" re/tools/subscriber_slots.py --check
"$P" re/tools/play_mount_scene.py --check
"$P" re/tools/play_mount_scene.py --check --client .gw2-build/client --ui-only
```

## 186. 对局控制器归属与暂停图标引用

〔观测〕在 `7bc666f4`，带控件的控制器叫 `LivePlayScreenControl`。同名查找会命中 24 B 的离线模型。现在启用 GDExtension 时，根节点持有的 15 字段类型为 `GraphwarPlayScreenControl`，Linux x86-64 release 仍为 144 B，debug 为 200 B。离线模型改为 `PlayScreenState`，无引擎构建保留兼容别名。生产实现放回模块顶层，按原版行号锚排列。

〔观测〕`file_structure.tsv` 的 10 行对应 9 个面板方法。行 71 和行 79 对应 `new` 与其环形初始化闭包。两个扫描器还交叉核对了 `clear_state`、`append_debug_text`、`append_function_entry`，共 12 个方法，所属类型和实现起始行一致。〔未知〕这只能定位待复核的实现。结算、文本和版式仍有委托给本地适配层的部分，不能由方法同名认定源码边界已还原。

〔观测〕Linux 2.0.60 的 `0x3ddcdb` 比较时钟对象 `+0x40` 的纳秒字段与十亿。分别写入 0、1、16,666,667、999,999,999，均选播放图标（加载器槽 `+0x258`）。十亿表示时钟运行，选暂停图标（`+0x268`）。每个值与当前无图标、播放、暂停三种状态交叉，只有不同时才设置。旧离线模型把十亿解释为暂停。现在诊断快照用冻结时长的亚秒部分表示有效值，只复现分支，不重建 `Instant` 内存。生产代码读 `is_paused()`。

〔观测〕两条分支分别在 `0x3ddd17 / 0x3ddebc` 持加载器借用复制纹理引用，释放借用后于 `0x3ddd55 / 0x3ddefa` 读当前图标，再于 `0x3ddd63 / 0x3ddf08` 复制引用比较。旧代码比较实例 ID，少一次复制。差异路径还会在 `0x3de10a` 调用设置接口。§184 的 373 处记录没有计入纹理复制。本轮跟踪原版 `0x41ce80` 与复原端 `RawGd<Texture2D>::clone`，30 帧共 62 次，含两次传入设置接口。开发库及带符号的 `player-build` 分别与原版对上扩展后的 435 处记录。发行玩家库另验八个界面状态。

```bash
P=.reference/venv/bin/python
"$P" re/tools/play_screen_process_oracle.py --check
"$P" re/tools/play_screen_scene.py --check
"$P" re/tools/test_file_structure.py
for flags in "--no-default-features --features player-build" "--features gdext-bindings"; do
  cargo test --release --offline -p gw2-re $flags \
    --test play_screen_ownership_truth
  cargo test --release --offline -p gw2-rebuild --lib $flags live_client_lifecycle_truth
done
```

## 187. 回放版式逐次查找控件

〔观测〕Linux 2.0.60 的 `enable_replay_buttons 0x3d9b50` 和 `disable_replay_buttons 0x3d9e40` 都有五段相同的调用顺序。每段复制根节点引用，经 `0x3ab190` 从根窗口查找 `Control`，再调用 `CanvasItem::set_visible`（槽 `0x9ba978`）。`0x4068f0 / 0x4066c0` 检查时分别带字符串 `clone / upcast_ref`。类型、名称与窗口入口另见 `shared_entries.tsv` 和 `graphwar_nodes_truth.jsonl`。

| 控件 | 回放 | 对局 | 缺失时的原版行号（回放 / 对局） | 列 |
|---|---|---|---|---|
| LeftButtonGrid | 隐藏 | 显示 | 591 / 605 | 113 |
| RightButtonGrid | 隐藏 | 显示 | 593 / 607 | 114 |
| FireContainer | 隐藏 | 显示 | 595 / 609 | 112 |
| LeftReplaysButtonsGrid | 显示 | 隐藏 | 598 / 612 | 121 |
| RightReplaysButtonsGrid | 显示 | 隐藏 | 600 / 614 | 122 |

〔观测〕在原版构造器生成的面板上逐次令一次查询返回空值，十个分支均命中 `src/graphwar_play_screen_control.rs` 对应的 `unwrap_failed`，只保留此前的设置。两次完整切换另验五次写入顺序、目标和值。缺件分支只在机器码执行中替代引擎查询，未在游戏进程中触发崩溃。

〔观测〕Godot 4.7.2 分别记录进入回放列表、打开录像、请求退出、返回列表、退出列表后的本地 `visible`。正常场景另加三组对照，在主场景之前放同名 `Node2D`，其下再放同名 `Control`。`30d88c42` 只在主场景内部找 `CanvasItem`，正常层级相同，三组外部控件的信号均为零。修订后开发版和发行玩家版四组均与原版相同。

| 先到的兄弟分支 | 原版外部信号数 | 对照结果 |
|---|---|---|
| 位置不动 | 10 | 进列表切换五处，退出列表复位五处 |
| 打开后移到主场景之后 | 5 | 退出列表查到主场景，原分支保持回放版式 |
| 首次隐藏左栏的回调内移到最后 | 1 | 后四次改主场景，打开录像后主场景左栏也隐藏 |

〔观测〕两条生产方法各自按顺序查找并写入，已去掉缓存五个节点的适配器。客户端自检只看场景中的五个实际属性。这里没有测量窗口像素。

```bash
P=.reference/venv/bin/python
"$P" re/tools/graphwar_nodes_oracle.py --check
"$P" re/tools/play_layout_oracle.py --check
"$P" re/tools/play_layout_scene.py --check
"$P" re/tools/play_layout_scene.py --check --client .gw2-build/client
"$P" re/tools/replay_openings.py --check --jobs 4 --client client --client .gw2-build/client
```

## 188. 结算时的客户端与头像槽

〔观测〕Linux 2.0.60 的 `EndingGame` 在 `0x3a6f50` 限定战役或多人模式。面板在场时，`0x3a6f84` 独占后端，检查 `+0x1f8` 的客户端，`0x3a6fb3` 独占对局面板，`0x3a6fbf` 调 `update_end_game_pop_up`。返回后释放两处借用，再显示弹窗。回放模式仍按 §154 处理。

| 原版入口 | 输入和调用次序 |
|---|---|
| `0x3da130` | 先在主场景下找两个 `Label`，再求本地队伍概览和胜负。`0x3da2e9` 读到 3 时保留旧文字、可见性和贴图。其余结果先写两个标签，随后逐槽复位 |
| `0x3da6ab..0x3da9fe` | 从 1 到 10，各查容器和三层 `Control`，然后隐藏该槽，依次清空皮肤、脸、帽子。三个子控件在各自容器下查找 |
| `0x3dac49..0x3dae1d` | 按玩家表顺序查队伍。胜方每人一槽，没有胜方玩家时才读取位置表，取首个合格实体。平局也需要至少一个有队伍的玩家或位置实体 |
| `0x3db3e0` | 查四个控件，取图形管理器，显示容器。`0x3db8c1 / 0x3dbbf1 / 0x3dbf27` 以当前 ID 的装扮名逐层查表，每次命中时借用加载器直至写完该层 |
| `0x3d9000` | 平局只查第一槽及其皮肤层，显示该槽并使用 `empty_set` |

〔观测〕[原版执行](../tools/play_endgame_oracle.py)在活动客户端上输入事件和结果字节，以合成贴图表和引擎边界替身核对 64 种本地玩家、电脑与胜负组合，另查 12 种装扮、十人顺序及位置兜底。令一次必需读取返回空值，五次管理器缺失均落 `src/graphwar_game_client.rs:152:49`。逐次扣除控件的 48 例命中面板原行 119、120、219–222、233–236、265、266。前两行在写标签之前，某槽第四个控件缺失时该槽尚未隐藏。这些缺件条件由探针注入。

〔观测〕[Godot 4.7.2 双端房间](../tools/play_endgame_scene.py)预填旧文字和贴图，在弹窗刚显示及下一帧分别读两个标签、十个容器和三十张贴图。`3ae325c1` 会剥掉 `skins/` 等前缀和空白，且优先从弹窗内取同名节点。原版按装扮名原文查表，从主场景开始按类型递归查找，忽略场景外的同名兄弟分支，也会跳过名字相同但类型错误的节点。§187 的回放按钮从整个窗口查找，两处起点不同。

〔观测〕修订后，14 个房间逐项核对。双人和十人场景分别核对各进程的查队顺序、头像 ID、槽号和皮肤，再按访问次序比较调用。开发版与带调试符号的玩家版各与原版对照 1,586 条调用和借用记录，发行玩家版只比较界面字段。玩家本人无装扮时，所属士兵的皮肤和位置不会填入玩家头像。未对比窗口像素或要求跨进程哈希桶同序。

〔观测〕`3ae325c1` 的整仓审计 75/76，战役夹具仍锁定早期玩家库 `f91f14cf…`，实载为 `181f416e…`。本节修订后用 `player-build` 从头采集四条战役记录，先与旧夹具比较全部确定字段，以新夹具另跑一遍，逐项检查实际装载库的指纹。三条失败流程各 176 项相符、一处靶子路径差异。通关流程 174 项相符，皮肤、脸、帽子三处路径不同。截至 `78f665e5` 仍保留六处路径差异，后续复测见[验证 §190](#190-贴图路径与缓存对象)。当时原版为 `res://…svg`，本地为 `res://assets/…ctex`。这些战役有随机开局，原始输入和计时分别记录。

运行时由 `GraphwarPlayScreenControl` 直接读取客户端。旧结算快照仅留在离线测试。开发版自检为每组输入建临时客户端，比较实际控件，不用这条路径推断连续多局的取号顺序。

双端场景与战役复跑须在只有本机回环接口的环境中执行。以下命令从仓库根目录运行。

```bash
export CARGO_HOME=$PWD/.reference/cargo-home CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
P=.reference/venv/bin/python
"$P" re/tools/play_endgame_oracle.py --check
"$P" re/tools/play_endgame_scene.py --check
"$P" re/tools/play_endgame_scene.py --check --client .gw2-build/client --ui-only
cargo build --frozen --release -p gw2-rebuild --lib --no-default-features --features player-build
"$P" re/tools/dual_end_pilot.py --check --strict-rebuilt-sha --rebuilt-so "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
```

## 189. 函数列表和保存提示使用的标签

〔观测〕[§58 的文本记录](../fixtures/play_text_truth.jsonl)给出了 Linux 与 Android 的调用参数。继续核对 Linux 2.0.60 的实际接收对象。`clear_state 0x3d8fd0` 从面板本体加 `0x38` 直接清空标签。`process` 在 `0x3dd2de` 取同一字段，`0x3dd312` 保存地址，`0x3dd794` 和 `0x3ddad3` 取回。`0x3dd7b3` 和 `0x3ddaef` 调 `append_function_entry 0x3d9590` 时首参已是标签。`append_debug_text 0x3d93c0` 的首参是面板。

〔观测〕截图和两类视频分两次独占面板。`0x3a5f4e`、`0x3a88e9` 调 `clear_state`，`0x3a7b33` 直接调引擎清空。`0x3a5f53`、`0x3a88ee`、`0x3a7b39` 分别归还借用，随后才重新借用并写保存结果。探针把直接清空也计入，只收面板字段本身。开发库从 DWARF 取字段偏移。

〔观测〕`d9acfeba` 的文字与样式相同，但追加公式、清空状态和写保存提示经由 `LiveRichTextSink` 内复制的句柄。两份句柄仍指向同一个 Godot 节点。修订后回放列表刷新直接传可变标签引用，媒体操作分两次借用面板。无引擎模型和实际界面分别验证。

| 同一引擎双端对照 | 观测字段 |
|---|---|
| 列表 7 组、91 处 | 六次公式条目，逐次核对接收地址相对面板的位置、借用、颜色、字号、描边、文字与四次弹栈 |
| 媒体 11 组、38 处 | 两个视频和一张截图。提示分别指向本次生成的文件，独立核实文件存在和扩展名后略去各自的临时目录与时间戳。每条提示压栈四次、弹栈三次 |

〔逐位〕使用 Godot 4.7.2，原版分别对照开发库和带调试符号的玩家库，上述调用中的 RGBA 四个 `f32` 位型、字号与描边整数一致。〔观测〕视频、截图分别解码为 4、89、1 帧。未比较编码文件内容或字形像素。以下命令用于已配置本地素材、带 `video-codecs` 和调试符号的构建，场景测试需隔离网络并启用回环。

```bash
P=.reference/venv/bin/python
"$P" re/tools/play_text_oracle.py --check
"$P" re/tools/play_screen_scene.py --check
"$P" re/tools/play_text_scene.py --check
"$P" re/tools/replay_export_scene.py --check --trace-debug
```

## 190. 贴图路径与缓存对象

〔观测〕[加载记录](../fixtures/resource_truth.jsonl)保留 119 次请求的原始字符串，包括 `res://hats//no_hat.svg`。重跑[构造与查询](#97-房间模板和贴图加载器)，Linux、Android、Windows 和四版 macOS 的双架构仍与同一份构造记录吻合。实际加载和解码只在 Linux 上比较。用同一 Godot 4.7.2、独立用户目录、Xvfb 与 Mesa 的兼容渲染器，按包清单中 142 条非插件 SVG 路径加一个别名查询。先做完所有缓存观测，再主动读图，以免测试改变缓存。

| 阶段 | 原版命中数 | 复原端命中数 |
|---|---:|---:|
| 载入场景前 | 0 | 0 |
| 载入 PackedScene | 30 | 30 |
| 实例化主场景，未挂树 | 137 | 137 |
| 挂树后 | 137 | 137 |
| 再等三帧 | 137 | 137 |

〔观测〕表中每一行检查路径集合。137 条包含双斜杠别名，对应 136 条规范路径。`basic_soldier`、`view_single_function`、`hide_extra_buttons`、`skins/cyan`、`skins/reference` 和 `faces/reference` 在此时尚未缓存，单独请求均成功。按原名再次读取全部返回同一对象，双斜杠路径与 `res://hats/no_hat.svg` 返回同一个实例。只构造两个根节点时，[六个时点的引用计数](../tools/resource_scene.py)现在直接使用双方相同的路径，仍为每份 119 个引用、118 个对象。

〔逐位〕两端逐条比对逻辑路径、尺寸、格式、缩小层数，以及含缩小层的 `Image.get_data()` 所算 SHA-256。143 次请求均一致。范围限于该渲染器实际读回的图像，未比较整屏或其他 GPU。

〔观测〕初始副本只带 36 份映射，实例化后命中 34 条。只补齐文本映射，143 条已可单独读取，启动仍只命中 34 条。加载器用源文件是否存在来决定是否尝试逻辑路径，本地只有导入后的容器。运行时改为查询 Godot 资源，编辑器启动阶段仍检查源文件。首次扫描注册扩展，已有缓存时再导入会更早构造对象。临时副本中直接在编辑器加载 119 个缺源文件的路径产生 357 行错误，修订后全新导入与再次导入都通过。换装检查也用同一路径取图，逐格比较 42 个对象的身份。

〔观测〕[四次战役流程](../fixtures/dual_end_pilot_truth.jsonl)每次 177 项一致。与 `78f665e5` 相比，仅先前六个差异字段的值改为原版路径，其他确定字段及面板哈希不变。三次失败改的是 `skins/target`，通关改的是 `skins/yellow`、`faces/regular_eyes` 和 `hats/soldier_helmet`。保留各端实测时刻、出生点和实际提交式。这是相同策略下的流程比较，四行都属于 `same_policy_divergent_inputs`。固定输入用另一个脚本核对。

〔观测〕运行两段标签检查时如果在两次启动之间替换开发库，后一次启动可能沿用早先的调试地址。已把[标签检查](../tools/play_text_scene.py)的符号读取与两次启动放在同一份临时副本上。

在已启用回环的隔离网络执行，下例的 `CARGO_TARGET_DIR` 参见交接文档。开发库需带符号，玩家库由构建脚本导入。战役复查使用与夹具对应的不含视频编码器的发行库。

```bash
P=.reference/venv/bin/python
"$P" re/tools/resource_oracle.py --check
"$P" re/tools/windows_resource_check.py --check
"$P" re/tools/macos_resource_check.py --history --check
"$P" re/tools/test_client_build.py Installation.test_stage_texture_remaps
for c in client .gw2-build/client; do
    "$P" re/tools/texture_paths_scene.py --check --client "$c" --reimport
    "$P" re/tools/resource_scene.py --check --client "$c"
done
"$P" re/tools/dual_end_room_truth.py --suite all --client .gw2-build/client
cargo build --frozen --release -p gw2-rebuild --lib --no-default-features --features player-build
"$P" re/tools/dual_end_pilot.py --check --strict-rebuilt-sha --rebuilt-so "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
```

## 191. 纹理构造函数与按钮查表参数

〔观测〕[§97](#97-房间模板和贴图加载器)的构造顺序在 Linux `0x4c9190`、Android `0x40c2f4`、Windows `0x1801791e0` 和四版 macOS 两架构复测一致。Windows 18 个具名入口包括构造函数和 17 个取图方法，复测中 295 次查询覆盖有图、无图与聊天键缺失时的异常。Mac 的表键分别含 `ViewFunctionMode`、`bool`。原版工件未给出所有源码中的类型别名或局部变量名。

| 按钮 | Linux 2.0.60 取键地址和散列入口 | Windows 2.0.60 取键地址和散列入口 | 键所在位置 |
|---|---|---|---|
| 函数列表 | `0x3dc66c`、`0x47e020` | `0x180194f6a`、`0x180065f30` | 面板加 `0x88` |
| 士兵姓名 | `0x3dc4ac`、`0x47ef40` | `0x180194d9a`、`0x180066ca0` | 面板加 `0x89` |

〔观测〕[Linux 原版隔离执行](../tools/play_subscription_oracle.py)检查 4 种键组合乘两张表各 4 种占用情况。空表跳过散列，非空表用控件字段的地址查表。实机场景中，每种层级有 3 轮查询，键对依次为 `(0,1)`、`(1,0)`、`(0,1)`。原版在散列入口读引用，开发库与带符号的玩家库在对应类型的取图函数读引用，字段偏移由各自的 DWARF 给出。

〔观测〕`b3be98fd` 在正常层级的六个键值均正确，却全部来自临时变量。此前同名 `GraphwarTextureLoader::new` 构造的是离线路径表，运行时另有 `GodotTextureLoader` 包装类型。该次修订把同名构造入口用于真实纹理，保留了离线路径表和类型别名。[§258](#258-贴图的键值与释放顺序)进一步分离二者。按钮直接按面板枚举字段、布尔字段的引用查表。两种层级每组 20 处记录分别对上，原有 14 处之外新增 6 个查表参数。发行版的 12 张表与 6 个直接槽位仍占 672 字节。〔推断〕函数显示状态的字段类型采用与表键一致的两值枚举。直接地址与散列类型支持这一判断，单看大小不能恢复原始声明。

〔观测〕复算还发现 `function_coverage.py` 只去了一层泛型，曾把 `GraphwarTextureLoader<Gd<Texture2D>, TextureHandle>` 的方法归到最后一个类型实参。对修订后的 `src/`、`re/scaffold/`、`re/tests/` 和 `re/examples/` 逐文件比较两版扫描器，只有 `new` 和 `field_layout` 的归属变化。原版分母和计数不变。新增反例要求嵌套泛型及带返回值的泛型约束均不能冒充外层类型，保留同一组中多个归属的人工复核。

```bash
P=.reference/venv/bin/python
"$P" re/tools/play_subscription_oracle.py --check
"$P" re/tools/play_mount_scene.py --check
"$P" re/tools/play_mount_scene.py --check --ui-only --client .gw2-build/client
"$P" re/tools/test_denom_owners.py
"$P" re/tools/global_triage.py --denom-outside --check-ledger
cargo test --offline --features gdext-bindings --test graphwar_texture_loader --test play_screen_ownership_truth
```

## 192. 准备页聊天和跨房间玩家行

〔观测〕Linux 2.0.60 [聊天回调](../tools/setup_control_oracle.py)和[根按钮调用](../tools/setup_chat_oracle.py)分别从注册的回调与按键分支进入。直接调用 `clear_state` 只传入纹理表引用，根节点进入该方法时才可观察到调用者的借用。两种入口分别核对。缺少按钮时跳过该按钮的查表。已有六组 88 步和根节点六条样本逐条复算，保留原[回调](../fixtures/setup_control_truth.jsonl)和[根节点](../fixtures/setup_chat.jsonl)记录。

| 入口 | 原版顺序 |
|---|---|
| 点击 `0x4d1f10` | 只更新按下的按钮。`0x4d2073` 查表、`0x4d2134` 写图、`0x4d2192` 释放借用，再写状态和弹窗可见性。 |
| 新消息 `0x4d2600` | 仅原状态 0 改为未读 2。准备与对局按钮分别在 `0x4d289f / 0x4d2a52` 查表，`0x4d29ae / 0x4d2b5f` 各释放一次，`0x4d2b99` 才写 2。 |
| 帧刷新 `0x4d3180` | `0x4d58f9` 借表后才查询弹窗可见性。状态 1 且弹窗已隐藏时，`0x4d5991 / 0x4d5ae3` 分别取键 0，复位状态后在 `0x4d5c03` 释放。 |
| `exit_game_setup` | 根节点 `0x3b2f8b` 调 `0x4c1ae0`，`0x3b2f90` 才释放。先清 `ChatBox`，逐个查表复位按钮，再写状态 0 并隐藏弹窗。消息向量保留。 |

〔观测〕[真实场景](../tools/setup_chat_scene.py)在隔离回环内使用两次独立 TCP 连接。三个图标按完整资源路径比较，聊天框取解析后的文字。`b2f1cda3` 的十个界面样本已与原版相同，内部却提前释放借用、把两个按钮合并为一次取图，还在清聊天框之前先查表。修订版把 `clear_state` 同名落点接入实际退房分支，移除自行读盘的备用实现。开发版与带符号玩家版逐项对齐 9 次回调或有效更新中的 50 次调用，含查表和传给 Godot 时的两次纹理克隆。空闲帧逐帧检查弹窗查询时的借用，帧数不参与比较。

〔观测〕六组重连共 39 个观察点。旧标签的实例号在各自进程内比较，绝对实例号不能跨进程对拍。`b2f1cda3` 退出后 8 帧已经删行，原版在大厅和下次建连后仍保留。修订版把清理留给[准备页可见时的玩家表和队伍表检查](#75-清理旧玩家行与回放列表点击)。同号同队、换连接号、先在隐藏页收资料三组均保留旧行，迟到的 `NameInfo` 原位更新。首个可见帧缺玩家、缺队伍或异队三组均释放旧行，缺名的新行留空。六组下一条消息到达时都重绘了前一间房的缓存消息。〔未知〕这些本地显示记录不能证明旧消息会向新房间重发，也没有测量公网同号同队的出现频率。

在只启用回环的网络命名空间中复跑，带符号构建用第一条场景命令，去符号构建只查界面。

```bash
P=.reference/venv/bin/python
"$P" re/tools/setup_control_oracle.py --check
"$P" re/tools/setup_chat_oracle.py --check
"$P" re/tools/setup_chat_scene.py --check
"$P" re/tools/setup_chat_scene.py --check --ui-only --client .gw2-build/client
"$P" re/tools/setup_room_live.py --check
"$P" re/tools/host_scene.py --check
cargo test --offline --features gdext-bindings --test setup_control_ownership_truth --test setup_control_truth
```

## 193. 准备页模式按钮和房名刷新

〔观测〕Linux 2.0.60 [设置探针](../tools/setup_mode_oracle.py)使用[准备页单帧入口](../tools/setup_messages_oracle.py)，保留原版报文解码、管理器、查表和按钮更新逻辑。场景句柄、贴图表的内容和 Godot 的读写调用由探针提供。在同一个客户端连续送入 `4 × 2 × 2 × 6 × 2 = 192` 种轴线、函数、轮次、限时、锁定组合。另查五个按钮的 32 种存在情况，分别覆盖准备页隐藏、可见、相同值重复送达和复位，再让四张模式表各缺少键 1。受控缺按钮试验从清零的缓存开始。

- `0x4d4651` 借贴图表，`0x4d467c` 取模式管理器并保持共享借用，`0x4d46df` 取回合管理器。轴线、函数、轮次、限时分别在 `0x4d473b / 0x4d48a0 / 0x4d4a41 / 0x4d4bbc` 以局部变量查表。轮次只在按钮存在时于 `0x4d49fa` 读取，先释放管理器借用再比较旧值。模式管理器和贴图表在 `0x4d4cf6 / 0x4d4d15` 释放。
- 按钮缺失时保留旧字段。按钮存在且值改变时，先记新值再查表，缺键不写图。锁定图标单独借贴图表，`0x4d4e65` 获取状态管理器，比较 `+0x1f2`，变化时从两个固定槽之一克隆。复原端已去除将枚举换成文件名、扫描按钮名称并尝试读盘的中间步骤。
- `process` 在 `0x4d4d56` 设房主编辑权限，非房主再经 `0x4d4de4` 更新房名。`force_title_update` 自行取后端，输入框或客户端缺失时不写，有两者时即使本地是房主也在 `0x4c49f1` 写入。两处写入期间后端借用值为 1、游戏状态管理器为 −1，参数指针和长度就是管理器的 `game_name`。两个入口的五构建调用边界仍按[独立检查](#164-用调用点核对行号跨度重叠的入口)记录。

〔观测〕[房间场景](../tools/setup_mode_scene.py)使用真实的回环连接。`5bd73692` 在 17 个界面观察点已与原版一致，但提前读了轮次，写图前已释放模式管理器，写房名时传递另行转换的字符串。修订后开发与带符号玩家构建各对齐 25 组更新中的 264 次调用。仅合并连续相同的空闲帧。隐藏引起的延迟刷新与最后一次主动刷新均发生在客户端移除后，分别保留两次空记录。对照运行删去最后一次主动刷新，原版与复原端各剩 24 组，写入次数不变。去符号玩家版只比较五个实际图标路径、文本与可编辑状态。〔未知〕缺键实验说明查表失败的处理，不代表发行包缺图。

```bash
P=.reference/venv/bin/python
"$P" re/tools/setup_mode_oracle.py --check
# Use a private loopback-only network namespace for the following runs.
"$P" re/tools/setup_mode_scene.py --check
"$P" re/tools/setup_mode_scene.py --check --ui-only --client .gw2-build/client
"$P" re/tools/setup_room_live.py --check
```

## 194. 准备页注册顺序与聊天按钮的生命周期

〔观测〕Linux 2.0.60 的 `GraphwarSetupControl` 在 `ready`、`process`、房名编辑、聊天提交、强制刷新房名时都从窗口查找 `GraphwarRootNode`。在[原版入口](../tools/setup_control_oracle.py)让本次查找失败，分别到 `652:127 / 813:137 / 462:133 / 494:133 / 474:133` 的解包失败分支。只让 `ready` 第 1、2、3 次取父节点失败，对应 `744:88 / 745:82 / 746:88`。只截到失败入口，不观察异常展开。

- `0x4cf746` 取得根节点后分别借用两次，先取后端再取贴图加载器。找到房名框立即连接 `text_changed`，随后在控制器上连接 `visibility_changed`。轴线、函数、回合、限时、锁定逐个查找并注册。聊天先查两个按钮，再分别注册。
- `0x4d070e / 0x4d07df / 0x4d08b0` 分别取父节点以查找弹窗、消息框、输入框。三个查询仍经场景树回到根窗口，找出首个名称和类型都匹配的节点。连接 `text_submitted` 后，`0x4d0a23..0x4d0a81` 和 `0x4d0c1c..0x4d0ce4` 分两次独占借用后端，依次订阅状态和聊天。`process` 的 `0x4d32a6` 在第二次借用根节点之前已持有后端共享借用。
- [房名和聊天](../tools/setup_request_oracle.py)的字符串转换在后端独占借用内，分别见 `0x4c2946 / 0x4c4618`。无客户端仍转换并保存房名，聊天跳过转换和发送。两个分支均在聊天框存在时清空，`0x4c4676` 清空后 `0x4c467c` 才释放后端。

〔观测〕按[注册表](../fixtures/button_callbacks.tsv)检查 `ready` 的八对 `FnOnce / FnMut` 入口。原版与本机 Linux 玩家版的八个捕获大小按源码顺序均为 `8, 8, 8, 8, 8, 56, 24, 96 B`。单击闭包持有被点按钮。聊天订阅持有两个可选按钮。原版探针对四种按钮组合在注册后清零控制器的 `+0xb8 / +0xd8` 两个槽，新消息和单击仍可更新先前注册的按钮，`clear_state` 只清聊天框、隐藏弹窗。此实验只改变模拟器里的控制器副本。捕获大小相同不能证明各字段的内存顺序一致。

〔观测〕[实机场景](../tools/setup_binding_scene.py)在普通房间核对 29 次注册相关调用、离线和在线输入共 15 次调用，以及每帧的查根、取后端、取加载器和相应借用值。开发版与带符号玩家版通过。三种构建（另含去符号玩家版）均比较 6 种窗口布局的 31 个观察点。`3fa17003` 在控制器挂树前改名、挂树后改名、移至同窗口另一个父节点时会漏刷新。先放同名异型节点、再在其下放正确类型会选中后者。注册后再把另一套控件移到窗口最前面，仍操作初始控件。对照结束前把控制器移回原父节点，避免拆场时它仍在运行而根已退出。〔未知〕这些人工布置不代表正常游戏会改名或重挂节点。

```bash
P=.reference/venv/bin/python
"$P" re/tools/button_callbacks.py --history --check
"$P" re/tools/setup_control_oracle.py --check
"$P" re/tools/setup_request_oracle.py --check
cargo build --release --frozen -p gw2-rebuild --lib --no-default-features --features player-build
"$P" re/tools/setup_closure_layout.py --check --rebuilt-so "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
# Run in a private loopback-only network namespace.
"$P" re/tools/setup_binding_scene.py --check
"$P" re/tools/setup_binding_scene.py --check --ui-only --client .gw2-build/client
"$P" re/tools/setup_chat_scene.py --check
"$P" re/tools/setup_mode_scene.py --check
```

## 195. 准备页玩家行的两次扫描与按钮注册

〔观测〕Linux 2.0.60 的 `GraphwarSetupControl::process` 有客户端且准备页可见时，先在 `0x4d33a8 / 0x4d3419` 取玩家和队伍。处理缓存时，先判断玩家还在不在，仍在时才查询队伍。对每队做两次相同的检查，第一次将失效行加入删除队列，第二次从缓存表中剔除它们。玩家还在但已无队伍时两遍都查队伍。玩家离开时两遍都跳过队伍查询。先处理完第一队的两遍，再处理第二队。

| 表偏移 | 首遍查队伍 / 排队删除 | 调用 `retain` / 入口 | 次遍查玩家 / 查队伍 |
|---|---|---|---|
| `+0x170` | `0x4d35ea / 0x4d366b` | `0x4d3686 / 0x444760` | `0x444868 / 0x444917` |
| `+0x1a0` | `0x4d37fa / 0x4d386b` | `0x4d3886 / 0x443de0` | `0x443ee8 / 0x443f97` |

〔观测〕两次 `retain` 的闭包均属于 `remove_old_players`（[四版 Mac 双架构](../fixtures/macos_retain.tsv)）。释放两项管理器借用后，先借用贴图加载器，才在 `0x4d3929 / 0x4d3983` 再取玩家和队伍。新行插入缓存后经 `0x4d3f71 / 0x4d41d6` 传入玩家号和行控件。已有行直接刷新。名字写入走 `0x4c1fe2 / 0x4c2028 → 0x3ec130`，保留 `String` 引用直到写完。首个房主查询 `0x4d449d` 前释放以上三项借用，外层后端仍共享借用。

〔观测〕`connect_entry_buttons` 在 `0x4c4cd1 / 0x4c4d0d` 重新查根并取后端。依次注册换队、移除玩家、增兵和减兵。每次查到按钮后立即注册，再查下一个。四个捕获各 16 B，原版中后端句柄在开头，玩家号在 `+8`。新增一行保留四个后端强引用。`0x4c537d` 在全部注册后才将 `+0x1f5` 设为 `None`。缺根或依次缺四个按钮时，原版 `unwrap` 行列为 `257:133 / 260:145 / 267:149 / 274:145 / 281:151`，只保留已完成的注册，原有房主标记不变。[指令探针](../tools/setup_rows_oracle.py)保留两轮扫描及真实注册，替代引擎对象和资源。[缺件探针](../tools/setup_request_oracle.py)在报错入口停止。

〔观测〕[回环场景](../tools/setup_entry_scene.py)按空房、缺队伍、首次分队、重复分队、换队、撤销队伍、再分队、离开、同号再进共九个状态检查行身份和名字。只合并连续且完全相同的调用序列，在首个房主查询处截断。开发版和带符号玩家版均与原版对上 14 组、548 次调用及其借用值。`62e2f8a8` 对照的画面字段与请求相同，但在第二次取玩家时没有加载器借用，保留行少一次队伍查询，新增行少一次查根。〔逐位〕四行各触发四个 `pressed` 信号，连同握手共 17 条有序请求，长度帧解出的 UTF-8 正文逐条相同。另测去符号玩家版的行和请求。〔未知〕没有模拟外部提前释放控件、鼠标命中或公网时延。

〔观测〕一次检查在收到这 17 条正文后又读到 2 个字节，没有记录字节值。延长观察的原版和复原端都在空闲时定期发出 `{"TickRequest":{}}`。另在 `drain` 收到 17 条后将下一次读取限制为 2 字节，再按通常流程续读。三种构建与原版共六次，均先见 `00 12`、再读完 18 字节时钟请求，最终无残留。〔未知〕第一次残留的实际内容。脚本现等最后一次按键后收到一条完整时钟请求再核对。仅将上述精确正文另计，仍检查握手、16 个按钮请求、顺序和零残留。

〔观测〕Windows 的 `get_child_node_by_name` 符号 `0x1d0d10` 转入按钮递归查找 `0x1cd280`。Linux 的标签、普通控件和横排容器走递归实例 `0x3ac770 / 0x3acb00 / 0x3adc50`。〔推断〕对这三类直接调用递归方法，消除 `62e2f8a8` 调试库多出的三个包装实例，仍保留按钮包装。优化前其他类型是否也曾写过包装调用未知。[结算场景](../tools/play_endgame_scene.py)在两端均按递归深度只记顶层查找，14 场的 1,586 次调用和借用对齐。

```bash
P=.reference/venv/bin/python
"$P" re/tools/macos_retain.py --check
"$P" re/tools/graphwar_nodes_oracle.py --check --windows --library client/libgw2_rebuild.so
"$P" re/tools/setup_rows_oracle.py --check
"$P" re/tools/setup_request_oracle.py --check
# Use the unstripped player build from the previous section.
"$P" re/tools/setup_closure_layout.py --check --rebuilt-so "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
# Use a private network namespace with only loopback enabled.
for probe in setup_entry_scene play_endgame_scene; do
    "$P" re/tools/$probe.py --check
    "$P" re/tools/$probe.py --check --ui-only --client .gw2-build/client
done
```

## 196. 准备页的连接地址与本机探测

〔观测〕Linux 2.0.60 的 `GraphwarSetupControl::process`（`0x4d3180`）在准备页可见性分支之后检查 `ip_dirty`（`0x4d5c0a`，对象 `+0x1f4`）。初始化时已置位，收到 `GameStateInfo::Setup` 再置位。`0x4d5c8d → 0x3ab290` 从自身查 `GameIpLabel`。缺标签或缺客户端都跳过写入，仍在 `0x4d626d` 清标志。下一帧不会自行重试。

〔观测〕`0x4d5cfc → 0x46b180` 取 `GraphwarClientConnectionHandler<TcpStream>`。`0x4d5d37..0x4d5d49` 复制连接地址，`0x4d5d53` 检查后端本地服务端是否存在。远端分支直接显示连接地址，端口为零也照写。`0x4d6229 → 0x3ec130` 将格式化后的字符串交给标签。处理器的共享借用保留到标签写完（`0x4d624e`）。多次查找节点时分别取自身句柄。

| 本地服务端路径 | Linux 调用点和结果〔观测〕 |
|---|---|
| 读取 `user://local_ip.config` | `0x4d5d7b / 0x4d5dc1` 只读打开并取文本。`0x4d5e5d / 0x4d5e63` 仅单独一个 `0` 跳过两次写入和探测，`0\n`、空串、`00` 都继续 |
| 探测前 | `0x4d5f12 / 0x4d5f5e / 0x4d5f84` 尝试写 `0` 并关闭。即使打开失败也到 `0x4d5ff1`，经槽 `0x9bc178` 调 `0x818ee0` |
| 返回地址 | `0x4d6029..0x4d6099` 成功则用新 IP 和旧端口重新构造地址。失败则保留原地址，含 IPv6 作用域号。注入 IPv6 成功值时不继承旧作用域 |
| 探测后 | `0x4d60b4` 起尝试写 `1` 并关闭，返回错误也走此处。读到 `1` 不能证明识别出了本机 IP。第二次打开失败也能留下 `0` |

〔观测〕[机器码检查](../tools/setup_ip_oracle.py)驱动原版回调，替代引擎文件操作和本机探测。共 65 例，含五种初态 × 两次写打开的四种组合 × 三类返回值，另查无客户端、缺标签、远端端口零、远端 IPv6 和单个 `0`。每例再跑一帧。只模拟打开失败，未模拟存储介质在写入中途出错。注入的 IPv6 成功值只验证上层处理。

〔观测〕[场景对照](../tools/setup_ip_scene.py)使用隔离网络和实际文件。每端同进程建房四次，依次使用文件缺失、`0`、`0\n` 和空文件。最终单字节分别为 `31 30 31 31`（十六进制）。仅回环时原版保留 `[::1]`。给回环添加指向 `192.0.2.0/32` 的测试路由后，三次实际探测都显示 `198.51.100.37`，第二房仍为 `[::1]`。两种环境下 `9d7fe658` 的 UDP 替代实现都在三次探测中显示 `127.0.0.1`。端口按各自本次连接核对。

〔观测〕远端用回环对端，收到第二次 `Setup` 才覆盖中间手动写入的 `wait`，不创建配置文件。每种网络中，开发版和带符号玩家版分别对齐原版建房 41 次、远端 7 次受检调用及借用值。去符号玩家版复查界面和文件。未据此推断真实局域网的可达性。

〔观测〕另外四份 2.0.60 映像均有从 `process` 直达 `local_ip_address::local_ip` 的具名调用。下表用 Windows RVA 和其他平台映像虚址，仅作静态核对。

| 平台 | 入口 | 调用 | 目标 |
|---|---|---|---|
| Android arm64 | `0x4d00a8` | `0x4d270c` | `0x76653c` |
| Windows x64 | `0xde640` | `0xe1496` | `0x5ad950` |
| macOS x86_64 | `0x155750` | `0x158448` | `0x491960` |
| macOS arm64 | `0x130e80` | `0x1334e8` | `0x3ed150` |

〔观测〕Windows DLL 文件偏移 `0x1648a87` 留有 `/local-ip-address-0.6.1/src/windows.rs`。Linux 含 `/neli-0.6.4/src/` 路径（如文件偏移 `0x1a171b`）。〔推断〕按 Windows 版本为 Godot 构建选用 `local-ip-address 0.6.1`，锁定 `neli 0.6.4`。其他平台的原始依赖锁文件未知。

〔观测〕另按[原版行号](../fixtures/file_structure.tsv)复查准备页方法顺序。`62e2f8a8` 合并实现块时把 `is_leader_local`（310–312）移到了三个输入回调和 `ready` 之后，产生四对互不重叠的逆序。现由两种构建共用同一实现，放在 `connect_entry_buttons`（257–281）和 `on_text_change`（462–464）之间。诊断快照和建房辅助移入开发用[诊断层](../scaffold/graphwar_setup_control_diagnostics.rs)。§164 的 31 对重叠记录无需改写。

```bash
P=.reference/venv/bin/python
"$P" re/tools/setup_ip_oracle.py --check --platforms
"$P" re/tools/method_boundaries.py --check
# Use separate namespaces. Never install the test route on the host.
for mode in plain routed; do
  unshare --user --map-root-user --net bash -ec '
    ip link set lo up
    opts=()
    if [[ "$1" == routed ]]; then
        ip addr add 198.51.100.37/32 dev lo
        ip route add 192.0.2.0/32 dev lo src 198.51.100.37
        opts=(--routed)
    fi
    "$2" re/tools/setup_ip_scene.py --check "${opts[@]}"
    "$2" re/tools/setup_ip_scene.py --check "${opts[@]}" --ui-only --client .gw2-build/client
  ' _ "$mode" "$P"
done
```

## 197. 长按按钮与圆弧绘制的源码边界

### 197.1 三个回调保留到何时

〔观测〕Linux 2.0.60 的 `GraphwarButton::ready`（`0x4e3f20`）依次连接 `pressed`、`button_up`、`button_down`。每次先取自身句柄再建 `Callable`（`0x4362f0`），随后 `base_mut`（`0x4dd630`）内部再取一次自身句柄，返回后连接（`0x3a0fb0`）。`0x4e3f40/0x4e3fb9/0x4e4032/0x4e40ab` 四处显式取句柄都到 `0x44b0b0`，最后一次用于读父节点。`0edaf9b4` 的循环只显式取一次，临时对象在循环体末尾释放。

〔观测〕`0x4e40da` 取父节点，`0x4e40f4 → 0x447d10` 转为 `Node`，`0x4e411d → 0x3aed10` 递归寻找 `AnimationRect`。`0x4e414f/0x4e416b/0x4e4187` 经接口 `+0xb10` 释放三个本地 `Callable`。按连接时的指针追踪，次序为 `button_down`、`button_up`、`pressed`，节点的三个连接仍有效。三个场景分别没有该节点、直接有同名 `ColorRect`、同名 `Control` 内嵌同名 `ColorRect`，递归入口各经过 2、1、2 次。〔推断〕依据失败分支 `0x4e41df`、`0x95fad0` 指向的 `gd.rs:449:14` 和 `0x1c41f6` 的 `Upcast failed`，用 `upcast::<Node>()` 表达父节点转换。

### 197.2 按压与动画各有时钟

〔观测〕[按钮分支](#104-按钮的字段和回调顺序)中 `0x4ef39d` 读取按钮时刻，有动画句柄才在 `0x4ef3e2` 再读钟，`0x4ef417` 请求重绘。松开在 `0x4ef6e9` 清动画时刻、`0x4ef714` 请求重绘。早期 Windows 样本有独立 `start/stop`（VA `0x1801ab050/0x1801ab100`）。替代时钟和引擎边界执行停止、启动、启动、停止、停止，每次先写状态，再借控件、请求重绘、释放借用。早期时间在 `+0x10/+0x18`，目标 Linux 在 `+0x18/+0x20`。〔推断〕将一次重绘放回 [两个历史具名方法](../fixtures/cross_platform_helpers.tsv)，按钮仅调用它们。2.0.60 的独立方法边界及动画句柄在场景中的赋值来源仍〔未知〕。没有给发射按钮增挂动画。

〔观测〕`0x4d8100` 的活动分支在 `0x4d8138/0x4d81e0/0x4d830a` 三次经 `0x44ac60` 取自身句柄，分别读取父控件位置、父控件尺寸和自身全局位置。`0x4d8485/0x4d84ed` 调 `0x8abca0` 画黑白两弧，`0x4d8503` 比较双精度角度。500 ms 恰好仍活动，多 1 ns 则画完再停。两次白弧的单精度终角相同。按钮长按文本在首次满足条件的处理帧就派发，不能用画完圆所需的时间推算按键延迟。

〔逐位〕[双端场景](../tools/long_press_scene.py)用同一 Godot 4.7.2，在单独创建的控件上临时写启动时刻并替换 `elapsed` 返回值，返回前恢复该字段。两侧各取中线两边、空闲及八个时刻，共 18 次绘制。由 `0x89fa23 → 0x887f30` 使用的接口 `+0x410` 定位引擎 `object_method_bind_ptrcall`，在另一进程用同一引擎内偏移核对。开发版和带调试信息的玩家版分别与原版及[原版指令对照](../tools/long_press_oracle.py)一致。32 份实参包括圆心及颜色的单精度位、四个标量拓宽后的双精度位、点数和抗锯齿开关。无头窗口宽度为零，两侧用不同的全局横坐标触发。未比较光栅化像素或墙钟计时误差。

### 197.3 能还原的源码位置

〔观测〕两种 Linux release 玩家构建从 `.data.rel.ro` 和相对重定位还原出的动画位置均与原版七项相同。`10:10/17:1/31:1` 对应派生和两段实现，`52:55/52:86/53:56/53:87` 对应两次取父节点和转型的错误出口。按钮三处宏位置为原版 `14:10/83:1/111:1`、本轮 `13:10/65:1/108:1`，仅列号序列相符。调试构建另有 `58:63`（窗口宽度除二）等记录，不能混算。两类改用 Rust 默认布局，发布版分别检查按钮 152 B 和动画 40 B 及各字段偏移。离线状态模型留在 `re/scaffold/`，玩家版直接调用绘制接口。〔推断〕局部变量名和语句拼写。

〔观测〕[注册检查](#140-类注册入口与回调表)原先假定结构体和两段实现同属一个 Rust 作用域。`0edaf9b4` 的根节点已经分居外层和 `node_class`。现从 `Struct` 入口定位类型，两个作用域各自的初始化地址须互斥，合并后须恰好等于三次登记与一次写表的地址。另核对初始化数组不缺项、不重复。前后两个发布构建均实际执行 48 个入口，12 个类、24 个表中回调符合，另核 744 次虚方法查询和同数错哈希。

```bash
P=.reference/venv/bin/python
L=.gw2-build/client/libgw2_rebuild.so
$P re/tools/long_press_callbacks.py --check --windows --history --player "$L"
python3 re/tools/test_gdext_registration.py
$P re/tools/gdext_registration.py --check --player "$L"
$P re/tools/gdext_virtuals.py --check --player "$L"
# 下列场景在仅开启回环的命名空间中执行。带符号玩家版可另传 --client。
$P re/tools/long_press_scene.py --check
$P re/tools/function_button_live.py --client .gw2-build/client
```

## 198. 根节点启动时的窗口方向与控件绑定

### 198.1 先固定窗口布局，再找场景控件

〔观测〕Linux 2.0.60 的 `GraphwarRootNode::ready` 先安装异常钩子。原版随后检查待发报告。复原端仍只在显式宿主中测试发送，见[启动与报告](#60-启动参数与崩溃报告)。`0x3a2f88` 取得一次可变基类借用，`0x3a2fac / 0x3a2fe8` 取树和窗口，窗口存在时才传 `LayoutDirection::LTR`。`0x3a302d` 释放这次借用，`0x3a303d` 再借基类，克隆用于控制器的节点。

〔逐位〕[布局探针](../tools/root_layout_oracle.py)在下列原版中执行从取树到布局设置后的分支。引擎接口由探针替代，提供两字的树句柄和有、无窗口两种返回，核对两次转型前的句柄、字符串以及传入 setter 的整型。窗口存在时接收同一窗口的两个字和参数 `2`，为空时跳过窗口检查和 setter。地址按各文件的 VA，Windows 保留映像基址。

| 2.0.60 | ready | 调用处 | Window::set_layout_direction |
|---|---|---|---|
| Linux x86_64 | `0x3a2e10` | `0x3a301f` | `0x8b3960` |
| Windows x64 | `0x1801c3690` | `0x1801c389e` | `0x180e1e100` |
| Android arm64 | `0x39a6f0` | `0x39a888` | `0x7ca040` |
| macOS x86_64 | `0x12b240` | `0x12b44a` | `0x4fa8d0` |
| macOS arm64 | `0x16cde4` | `0x16cf70` | `0x4663bc` |

〔观测〕两种 Mac 架构都有相同的变化。在首次 `base_mut` 到调用具名函数框查找之前，2.0.53 各有五处调用，依次为借用、类型检查、释放、类型检查和转换。2.0.54 各有十三处，增加一次借用及其中的窗口方向设置，调用点为 `0x1150b5 / 0xa1860`。2.0.57 仍见 `0xc310a / 0xbc67c`。四份带设置的历史切片也执行了上述两个分支。〔未知〕这一改动在别的平台何时引入。无窗口的对照只到 setter 后，后面的全局查找仍要求窗口存在。

### 198.2 查找与初始化顺序

〔观测〕[场景树探针](../tools/graphwar_nodes_oracle.py)从 Linux 各处已取得节点的指令执行到选中或失败分支。七节点合成树上每种查找都选择先遇到的可转换后代。全部类型不符时，六处进入 `unwrap`，两处把空值留给后续逻辑。位置在原版 `src/graphwar_root_node.rs`。

| 次序 | 根或子树 | 目标 | 递归体 | 未匹配 |
|---|---|---|---|---|
| 1 | 窗口 | GraphwarFunctionInput | `0x3ad900` | 1313:98 |
| 2 | 窗口 | GraphwarPlane | `0x3adfe0` | 1329:90 |
| 3 | 本节点 | PlayScreen，Node | `0x3abd20` | 1342:109 |
| 4 | 本节点 | ScreensControl，Control | `0x3acb00` | 1352:128 |
| 5、6 | 本节点 | IAP_holder、Ad_holder，Control | `0x3acb00` | 可空 |
| 7 | 窗口 | GraphwarAdSwitch | `0x3ae320` | 1375:111 |
| 8 | 本节点 | VersionLabel，Label | `0x3ac770` | 1402:132 |

〔观测〕三次窗口查找另测根窗口为空，均在进入递归前到 `src/graphwar_nodes.rs:8:62`，与 11 个独立入口共用出处。2.0.53、54 的 Mac 双架构在 `ready` 中按相同顺序直接调用这三个类型的 [`get_node_by_name`](../fixtures/macos_history_delta.tsv)。〔推断〕复原端采用这三个泛型实例。`--library` 把它们与 Linux 的 29 组独立方法和类型分列，`--windows` 仍额外核对一个按钮包装。局部查找按[准备页的处理](#195-准备页玩家行的两次扫描与按钮注册)直接进递归。这一组没有新增 Linux 独立入口。

〔观测〕Linux `0x3a3277 / 0x3a337b` 两次借函数框，随后绑定棋盘。`0x3a37be` 收普通按钮，`0x3a399a` 先在当前节点下找对局页，`0x3a3a7d` 创建键盘，`0x3a3b1c` 才取屏幕容器。只将直接子节点中能转成 `Control` 的项写入表。对局面板、战役存档与关卡显示、大厅、玩家页及商品、回放依次进入 `0x3a3dea / 0x3a3ec5 / 0x3a3eda / 0x3a3f14 / 0x3a3f8c / 0x3a4000 / 0x3a4046` 的调用。

〔观测〕[玩家页构造探针](../tools/player_screen_new_oracle.py)在 `0x4f8770` 内部进入 `0x4f8990`，借用计数为 −1，隐藏两个遮挡层后返回。现在桌面端 `GraphwarPlayerScreenControl::new(node, config)` 在构造时调用 `unlock`，根节点保存实例后再 `load_items`。离线宿主用 `without_node(config)`。此处的 `unlock` 仅调整玩家页可见性。

〔观测〕两次平台容器查找与广告开关就绪后，`0x3a439c / 0x3a4413` 创建音频控制器并应用静音偏好。然后连接权限回调。`0x3a45c8` 检查购买容器之前已经创建确认、待定、拒绝三个 callable，有容器才依次连接。最后查版本标签并写入 `2.0.60`。

### 198.3 双端场景与反例

〔观测〕[根节点场景](../tools/root_ready_scene.py)以同一 Godot 4.7.2 分别加载原版和本地库。五种英文、阿拉伯语和窗口初值组合，加六种树变体。带符号的开发版与玩家版各对齐十组 41 次及一组 38 次外层调用（各 448 次），不展开嵌套工作。缺购买容器的一组只少三次连接。此处旧统计只核连接有无，标志和派发时机见 §387。去符号玩家版复核相同的界面字段。以下旧版对照使用 `7fe2bb8a` 的开发库。

- 初始从右向左显示时，原版进入主菜单后恢复从左向右。在 1920 × 1160 的测试窗口，阿拉伯语默认方向下主菜单两列的横坐标为 156 和 962，旧版为 1004 和 198。此项只测布局，不推及文字塑形。
- 主场景外更早的函数框、错类型同名父节点下的有效函数框都优先接收测试字符。额外的函数框禁用每帧处理。更早的 `PlayScreen` 只有在本根节点内才能接管键盘。在错误类型的 `ScreensControl` 后仍能找到正确容器并进入关卡，旧版在这一组未加载五个音效。
- 六组经 `Window.push_input` 送入鼠标移动、按下和松开，经过主菜单、首关和开始按钮。棋盘上两处先命中 `ViewFunctionsLabel`。仅在测试副本中隐藏覆盖层后，原版的 `EffectDrawer` 收到按下和松开，旧版交给 `GraphwarPlane`。三个绘制器在原版启动和开局后都保留 `mouse_filter=0`，旧版统一写 `2`。这个强制设置现仅供合成场景显式调用。〔未知〕实体设备的触控路径。
- 根节点结构体与两段 Godot 实现已同处原模块。引用它的场景探针从当前库的 DWARF 读取字段位置。回放导出时，若库中保留诊断用 `reset_for_match` 就继续监测额外调用。两份带符号库均对齐六次按键的 33 项记录，去符号版也检查实际导出的两段视频和截图。

```bash
P=.reference/venv/bin/python
"$P" re/tools/root_layout_oracle.py --check --history
"$P" re/tools/graphwar_nodes_oracle.py --check --windows --library client/libgw2_rebuild.so
"$P" re/tools/player_screen_new_oracle.py --check
# 下列场景需仅启用回环。带符号玩家版可用 --client 指定独立客户端目录。
"$P" re/tools/root_ready_scene.py --check
"$P" re/tools/root_ready_scene.py --check --client .gw2-build/client --ui-only
"$P" re/tools/replay_export_scene.py --check --trace-debug
```

## 199. 音频构造器与静音按钮查找范围

〔观测〕Linux 2.0.60 的音频控制器在后端独占借用期间构造（`0x3a433d..0x3a43a4`）。[原版构造探针](../tools/audio_start_oracle.py)保留读取、分配、订阅和失败分支，给引擎提供合成 WAV 与句柄。原版场景中的真实文件另由下述两端进程读取。

- `0x4bf58b / 0x4bf5b2 / 0x4bf5e3 / 0x4bf624 / 0x4bf655` 依次加载 [五个音效](17-resources.md#31-五条-mp3-音效与事件映射)。`0x4b1da0 → 0x40b8b0 → 0x448540` 的类型查询经 `0x9bb3b8 → 0x8b0c00`，执行注册闭包读到的目标类为 `AudioStreamMP3`。
- `0x4bf681 → 0x3eaa00` 读 `humm.wav` 的原始字节，`0x4bf6c3 → 0x50a080` 解析 WAV，`0x4bf8d2 → 0x3bfdd0` 收集有符号 16 位样本。Linux 库内有 `hound-3.5.1/src/read.rs`。复原端由同版依赖解码。当时为测试单独提取了 `read_humm`，另用 `sound_path` 兼容素材目录。§368 已把解码移回构造器，路径兼容仅留在开发侧。
- `0x4bf9e0 → 0x5238c0` 在构造 `Rc` 时按名查找 `MuteButton`（`0x523a26 → 0x3ab390 → 0x3af0a0`）。从窗口搜索 `Button` 的类型见[节点记录](../fixtures/graphwar_nodes_truth.jsonl)。找不到就到 `0x523b51` 的 `Option::unwrap`。此时四条订阅均未注册。
- `0x4bfa07` 独占借用控制器，`0x4bfa63 / 0x4bfab9 / 0x4bfb0f / 0x4bfb65` 各经 `0x9bb030 → 0x514b40` 注册一个监听器，`0x4bfb6b` 归还。四次进入时强计数为 1，含内部保留位的弱计数为 3、4、5、6。回调身份见[播放记录](../fixtures/audio_control_truth.jsonl)首行。
- [静音探针](../tools/audio_mute.py)补测总线索引为 −1。Linux 两个设置入口和 Windows 更新及两个设置入口仍把索引传给 `set_bus_mute`。这是模拟引擎返回值，正常测试场景的 `Master` 索引为 0。

**输入分界**

〔逐位〕[13 条合成记录](../fixtures/audio_start_truth.jsonl)中五份正常 WAV 的输出与复原端一致。单声道和双声道均依次保留 `0, −1, 32767, −32768`，未混合声道。8 位 `0, 127, 128, 255` 转成 `−128, −1, 0, 127`。零长度数据块得到空向量。偶数长度的 `JUNK` 块后能读到样本。

〔观测〕在原版的四份读头失败样本中，空文件、坏头、缺数据块、带填充的奇数长度 `JUNK` 块都先输出两条调试信息，后在原版 `graphwar_audio_control.rs:245:41` 失败。截断样本、24 位整数、32 位浮点在 `247:71` 失败。前述七份在复原端也都解码失败。第十三份只替换按钮查找结果，原版失败位置为 `255:90`。未在实际玩家进程强制触发退出。开发工具 `audio_probe_missing_assets` 只做目录预检，不能代表正式构造器可在缺资源时继续启动。

**真实场景**

〔观测〕[启动对照](../tools/audio_start_scene.py)在临时配置中分别写入静音和非静音，组合正常场景、先遇到同名标签、标签下另有同名按钮、先遇到主场景外按钮，共八组。在本地按钮触发两次 `pressed` 信号，分别在启动、发信号时及后续帧检查图标、总线和配置。`0eebbc18` 的开发库在普通场景对齐，两种外部按钮样本（分别预置静音、非静音）都误改了场内图标。当时三种构建各通过 40 组界面及存档快照。旧验证统一去掉了复原端路径的 `assets/` 前缀，不能据此断定实际参数相同。两份带符号库各核对每端 192 个步骤，包括加载路径、弱计数及后端、纹理、配置、音频四处借用计数。去符号版只比界面和存档。

〔逐位〕两份带符号库与原版构造器返回时的 PCM 均为 130,109 个 `i16`，内存字节的 SHA-256 均为 `4143c0f915bed79a7fdb638750a7b429c7bfc07aac3339802134557a3ac7d9f0`，与本地 WAV 数据区一致。没有记录音频内容。〔未知〕最终设备输出、混音延迟与削波。

```bash
P=.reference/venv/bin/python
"$P" re/tools/audio_start_oracle.py --check
"$P" re/tools/audio_control_oracle.py --check
"$P" re/tools/audio_mute.py
cargo test --offline -p gw2-rebuild --lib --features gdext-bindings wav_tests
# 以下只开回环。带符号玩家版另加 --player，用 --client 指向 §368 独立工程。
"$P" re/tools/audio_start_scene.py --check
"$P" re/tools/audio_start_scene.py --check --client .gw2-build/client --ui-only
```

## 200. 重复订阅与开局顺序

### 200.1 重复订阅也构造回调表

〔观测〕§109 核对了登记结果。另查同一事件已有订阅时构造了什么。Linux 2.0.60 的 `GraphwarEventHandler::subscribe_to_event` 在 `0x3d4cf9` 找到已有桶，保存位置、清除 `r13` 后跳到 `0x3d4d12`。新旧两路都执行 `0x3d4d36..0x3d4d3a`，将线程内下一张表的序号加一。`0x3d4d68` 才根据 `r13` 决定是否使用新表。已有桶在 `0x3d4e02` 释放临时值，随后在 `0x3d4e15` 取订阅号。

〔逐位〕[事件处理器实验](../tools/event_handler_oracle.py)依次登记 Tick、Tick、NewConnection、Tick、NewConnection、EntityRemoved。每步比较存活桶的事件编号、内表序号相对第一张表的差值和下一订阅 ID。最终内表序号为 `0,2,5`，下一 ID 为 7。§109 所列五份 2.0.60 及三版历史 macOS 的六份切片均相同。未证明源码选用的具体表达式。

〔观测〕Linux 本地开房时，玩家和士兵管理器的构造入口在 `0x450f8b → 0x455410`、`0x450fd7 → 0x455760`。分别从 `0x455422`、`0x455772` 调 `0x522890`，开始创建所有权表，再订阅新连接与实体移除事件。`0x522902..0x522906` 递增与回调表共用的线程序号。`0x522934` 将本次使用的序号写入分配块 `+0x50`。

在同一进程先后两次开房，分别统计服务线程上回调表的构造次数。原版数 `0x3d4d36`，开发版按回调表类型定位 `new` 或 `default`。每次取订阅号时封存上次取号以来的构造次数。这里只计回调表，不含其他容器。〔观测〕

| 阶段 | 已取订阅号 | 不同事件名 | 原版构造 | 旧版构造 | 修正后构造 |
|---|---|---|---|---|---|
| 进入玩家管理器 | 44 | 44 | 44 | 44 | 44 |
| 进入士兵管理器 | 46 | 44 | 46 | 44 | 46 |
| 完成订阅 | 88 | 44 | 88 | 44 | 88 |

第 45、46 条分别再次订阅 `new_connection_event` 和 `entity_removed_event`。`4e00185f` 的 `or_default()` 从第 45 次起跳过了每个已有桶的构造。改为 `or_insert(Subscribers::new())` 后两次开房各有 88 次构造，每个订阅仍只取一个号。

### 200.2 固定输入的开局对照

〔观测〕[双端场景](../tools/room_opening_scene.py)从各自独立的存档启动，运行 Godot 4.7.2。每组同进程连续建立两个房间，各有一个由驱动控制的玩家和一个机器人，开局后不发射即退出。8 组覆盖三组哈希表输入、同时模式、减员至各 1 兵、增员至各 3 兵、只改游戏随机输入、两路都改。仅向本机游戏服务线程提供指定测试输入。未固定所有线程和实际时钟。

对照以原版为基准，按服务线程发送顺序保留开房至退出间的通知。排除 `TickReply`，省略 `NameInfo.name`、`GameNameInfo.game_name` 与 `EndOfTurnInfo.end_of_turn_tick`。每次只允许一个本地连接，引用均须与本次分配一致，再统一记为 `local`。验证重复同步的位置没有遗漏。对象键排序，保留数组与通知顺序，对转换后的 JSON 求 SHA-256。不能推及原始报文字节或整局 AI 行为。

〔观测〕`4e00185f` 的发行构建与原版在 16 间房发出的首轮位置记录顺序都不同。15 间房有同 ID 士兵位置改变，共同的 63 个士兵中 51 个位置不同。忽略编号后，11 间房的坐标和半径多重集仍有差异。减至每人一兵的第一房，原版移除 `231,234`，旧版移除 `230,234`，坐标多重集未变。12 间房的回合通知不同，其中顺序模式 14 间房有 3 间首个玩家不同。

〔观测〕独立编译 `4e00185f`，仅将回调表改为每次都构造。与原版逐房比较 [16 行开局记录](../fixtures/room_opening_truth.jsonl)，64 个士兵的编号、位置与半径相同，回合通知相同。共 2,296 条归一化通知，每间房的条数与序列摘要均相同。开发版、带符号玩家版、含视频编解码器的发行版分别复跑，均与原版对上同一份真值。三组双人各两兵的 A、C、B 实验中，第一房的第一条 `TurnInfo` 恢复为 `(232,233)`、`(232,234)`、`(232,234)`，第二房的首兵仍为 450、446、450。见[跨房生命周期](id-lifetime.md)。独立的顺序影响分析见[给定桶序时的开局随机数消耗](12-rng.md#31-给定桶序时的开局随机数消耗)。

```bash
.reference/venv/bin/python re/tools/event_handler_oracle.py --history --check
unshare --user --map-root-user --net bash -ec '
  ip link set lo up
  P=.reference/venv/bin/python
  "$P" re/tools/room_opening_scene.py --registrations
  "$P" re/tools/room_opening_scene.py --check
  "$P" re/tools/room_opening_scene.py --check --client .gw2-build/client
'
```

`--registrations` 要求带调试符号的开发版。`--check` 可用保留服务线程符号的玩家版。将 `--client` 指向独立构建和导入的旧版目录，可复验上述差异统计，预期检查失败。

## 201. 机器人搜索输入与死亡确认

### 201.1 控制第一房的机器人搜索

〔观测〕[连局实验](id-lifetime.md)的 G4c 固定服务线程的两组输入，机器人另开工作线程。§200 的修改后再跑全组，七组固定开局中，G4a/b/c 的三组零发退出与 G2b 的两组原房实验在检查器列出的字段内相符。G2b 中的两端分别都发出过 3 条和 1 条 `FunctionFire`，旧对照未比较全部函数文本。其余两对仍有开火以后的差异。其中 `g4c_seedB_wait` 的第一房都由 234 先发，原版提交 `(-23.77/(21.75+x))`，复原端提交 `(-2.24/(0.22+exp((-3.30+x))))`。前者命中 230，后者命中 230 和 231。另一对同时模式在规定帧数后退出，一边已经切换回合，另一边仍在执行。仅凭开局输入无法断定分歧发生在结算中。

〔观测〕[双房脚本](../tools/bot_opening_scene.py)沿用 B 组输入，顺序模式，双方各两兵，按钮 `add_bot_3`。每次运行隔离存档。第一房的组 1–3 等机器人交还回合，组 4 等指定界面（§201.3）。退回大厅重建后，第二房等 5 帧。原版 Linux 2.0.60 限定在工作线程闭包 `0x438780` 内，复原端以调试符号选同一层闭包或优化后的线程入口。仅在游戏库内、这个独立线程的一次搜索期间，依次给它 15 份 32 字节测试输入。组号为 `c` 时，第 `i` 份是 `c + 256 × i` 的 32 字节大端表示，`i=0..14`。少一次、多一次、线程错位或次序不符均失败。普通 `--suite` 不启用此控制。

| 组 | 命中士兵 | 命中特效 | 爆炸 | 退出时移除特效 | 第二房首兵 |
|---|---|---|---|---|---|
| 1 | 230 | 236 | 237 | 238–240 | 451 |
| 2 | 无 | 无 | 236 | 237–240 | 451 |
| 3 | 无 | 无 | 236 | 237–240 | 451 |
| 4 | 230、231 | 236、237 | 238 | 239、240 | 451 |

〔观测〕每次启动共 460 次取号。四次的第二房中，第一名分配到号码的士兵是 451，初次 `PosInfo` 的顺序是 454、451、455、452，第一条 `TurnInfo` 属于 450 的士兵 452。首兵、首个位置和首先行动的士兵分属三个观察点。组 4 的两种退出命令与多出的空回放见 §201.3。

〔逐位〕按 §200.2 的归一化规则，另将第一房的激活、特效及排队死亡时间改为相对 `FunctionActive.active_tick` 的差。四组两房每端共 1,195 条归一化通知，[记录](../fixtures/bot_opening_truth.jsonl)中的逐房 JSON 摘要相同。包括提交文本、修正文本、`FunctionPoints` 携带的 `start_x/start_y/end_x`、特效与换回合。开发版与带符号玩家版另核对 `[取号值, 类别, 线程角色]` 顺序摘要。发行版内联取号，只比通知和录制结果。未逐点比较客户端生成的轨迹，也未固定机器时间。〔未知〕早期自然对局中的工作线程输入和 G4c 同时模式后续搜索的等价性。

### 201.2 死亡确认有时会在回放里出现两次

〔观测〕组 1 对 230 的死亡，原版一次在 tick 391 记两条，开发版一次在 585 记一条，带符号玩家版一次在 590 记两条。服务端都只发一条确认，分配一次命中特效。为区分来源，[时序对照](../tools/life_confirmation_scene.py)用房名事件标记三批通知，分别在 (1, 90)、(90, 156) 和 156 之后送到。原版和三种复原库各录得 35 条事件。除了外部通知到达刻，回放里的次序、载荷和两个触发刻均符合下表。

| 实体 | 输入 | 记录的变化 |
|---|---|---|
| 11、15 | 已排到 90，提前确认死亡或存活 | 都只在 90 记死亡 |
| 12、13 | 已排到 90，只有 12 在触发后再收到死亡确认 | 12 记两次，13 只记一次 |
| 14、18 | 14 直接死亡，18 排到 90 后再收到存活 | 14 只记末批，18 先死后活 |
| 16 | 同一 tick 重复排队 | 90 记两次 |
| 17 | 排到已过去的 1，前后都收到死亡确认 | 本次实验内均被抑制 |
| 19 | 排队后移除，末批收到死亡确认 | 90 未触发，末批记一次 |
| 20 | 排到 90 和 156，中间及末批各确认一次 | 两次定时死亡及末批确认，中间一条被抑制 |

〔观测〕Linux `0x3e38dd..0x3e39b3` 扫描所有待处理桶，在 `0x3e39a4` 找到该实体便到 `0x3e435e` 收尾。未找到时 `0x3e43df..0x3e4435` 取当前 tick 并调用 `set_alive`。定时路径 `0x454020..0x4540c5` 只取当前桶，每个条目都在 `0x4540aa` 调用 `set_alive`。因此提前收到确认时，另一个未来时刻的排队也会抑制它。复跑命令如下。

```bash
unshare --user --map-root-user --net bash -ec '
  ip link set lo up
  P=.reference/venv/bin/python
  "$P" re/tools/bot_opening_scene.py --check
  "$P" re/tools/bot_opening_scene.py --check --client .gw2-build/client --wire-only
  "$P" re/tools/life_confirmation_scene.py --check
  "$P" re/tools/life_confirmation_scene.py --check --client .gw2-build/client
'
python3 re/tools/test_bot_opening_scene.py
```

### 201.3 结算弹窗和准备页使用不同的退出命令

〔观测〕组 1–3 等机器人一枪后交还本地玩家。合入 `b3ac5997` 时，旧驱动等固定 972 帧，两次都在开发版首例的 `ExecutingResults` 退出。只收到前 153 条，原版末尾另有 `TurnCountInfo`、`TurnInfo`、`EndOfTurnInfo`、`GameStateInfo`、`FunctionInfo`。现等函数输入框由只读变为可编辑，再核对服务器已从执行切回等待且行动人已变。一轮开发版对照中从按开始到发射约 12.05 秒，原版约 2.72 秒。另一轮玩家版约 2.82 秒，原版约 2.72 秒。三者均收到 158 条，归一后摘要相同。耗时含跟踪开销，不能据此确定机器人时限。

〔观测〕组 4 在 `40a82847` 等固定 972 帧，有一次回到准备页后触发了隐藏控件的退出命令。原版另一次只等 655 帧，弹窗还在。两次都记下 156、0、142 条，旧检查器要求先看到 `Setup`，错拒了第二次。改等 780 帧时两端也可能处在不同界面。现在用相同输入等到 `EndGamePopUp` 再分别执行下表操作，按文件名顺序记录事件数。带符号玩家版和优化版各另跑一轮。死亡确认的早晚可影响首份记录条数。

| 操作 | 原版 | 开发版 | 第一房归一化通知 |
|---|---|---|---:|
| 返回准备页后触发 `exit_game_setup` | 156、142 | 158、142 | 159 |
| 弹窗可见时直接触发 `ask_exit_play → exit_play` | 156、0、142 | 156、0、142 | 158 |

〔逐位〕两条路径仅相差准备页最后一条 `GameStateInfo(Setup)`，其余归一化通知、下一房摘要和带符号构建的取号顺序摘要均一致。检查器分别要求两份和三份文件。弹窗实验等 1.25 秒隔开两次按秒命名的保存，要求中间一份为空且摘要符合 §30 的 20 字节 gzip。〔未知〕脚本直接触发信号，没有证明玩家可用鼠标穿过弹窗操作对局页，也不能为历史冻结语料里的空文件确定成因。同一场景的逐条存盘对照、重复死亡和灰烬特效顺序见[§255](#255-结算保存与两轮灰烬特效)。

## 202. 生命确认和重发时的访问顺序

### 202.1 收到死亡确认时，时钟要留多久

〔观测〕Linux 2.0.60 的远端处理器在 `0x3e38eb` 取得生命管理器，`0x3e3912` 增加共享借用。找到待死亡的 ID 时，`0x3e39a4 → 0x3e435e` 归还借用，跳过时钟。未找到时也先归还借用。`0x3e43e3` 取得时钟，`0x3e43f9` 检查其借用字为零，`0x3e4415` 读取 tick。`0x3e4425` 独占借用生命管理器，`0x3e4435` 调用 `set_alive`。`0x3e443a` 归还借用，`0x3e443f` 和 `0x3e4454` 依次释放时钟和生命管理器的临时强引用。时钟在写入时仍有强引用，借用字已经为零。

〔观测〕[十实体实验](../tools/life_confirmation_scene.py)对每次远端派发按线程跟踪两个模块的取得、写入和返回。两列数值依次为强引用数、借用字。下表限本次客户端装配。

| 入口和动作 | 次数 | 写入时的生命管理器 | 写入时的时钟 |
|---|---:|---|---|
| 27 直接更新 | 15 | `2, −1` | `4, 0` |
| 27 仍有排队，略过 | 5 | 无写入 | 未取 |
| 28 排队 | 11 | `2, −1` | 未取 |
| 30 切换状态 | 1 | 无上述两种写入 | 未取 |

〔观测〕返回时生命管理器为 `1, 0`，取过时钟的 15 次时钟均为 `3, 0`。修正前，开发版和带符号玩家版在 15 次直接写入时都已降至 `3, 0`，但同样能录下 §201 的 35 条事件。修正后原版与这两种构建的 32 组调用顺序、参数及计数相同。优化版只检查连接和录制。〔未知〕未从借用字推定原作者读取 tick 的具体 Rust 表达式，也未观察到这个引用提前释放造成玩家可见差异。

### 202.2 按实体重发当前状态

〔观测〕Linux `0x454139 → 0x453c60` 先取所有实体 ID，返回时生命锁已释放。随后每个 ID 在 `0x45419b` 重新加锁，`0x454244` 比键，存在才在 `0x4542c1` 发 27，`0x4542eb` 解锁后再取下一个。旧复原端一次持锁遍历所有键值。新路径保留取键后查不到值就跳过的分支。普通写入 `0x454b40` 更新存活表和死亡时间表，`0x454c1f` 解锁后才在 `0x454c60` 发 27。定时入口 `0x454070` 移走当前桶，`0x454095..0x4540aa` 逐个写入，`0x4540c5` 释放非空分配。仅离线预测器需要取回这批 ID。

〔逐位〕[Linux 事件泵](../tools/life_team_oracle.py)复验 §18 的锁字和每次重发顺序。[Windows 2.0.60 x64](../tools/windows_life_oracle.py) 按 COFF 名和 RVA 定位九个管理器方法。复用同一份 [63 步夹具](../fixtures/life_team_truth.jsonl)，核对生命状态、死亡 tick、实体键、完整待死亡桶和 49 条生命通知的有效字段。重发只比多重集，定时处理保留顺序。261 次 `is_death_queued` 中 74 次返回真。Windows `0x18011b657` 取键，`0x18011b6b8 / 0x18011b7d7 / 0x18011b800` 逐项加锁、入队、解锁。模拟器初始化空表和空闲锁，替代分配、内存操作和事件队列入口。跳过队伍操作，不启动 Windows 或 Godot，也不模拟另一线程中途改表。

〔观测〕Windows `0x18011aee0` 有独立的 `GraphwarLifeManager::is_death_queued`，`0x18011af80` 比较每个 ID。Linux 由远端入口内联完成同类扫描。Linux 与 Android 的九个带行号方法所引用的原版行分别为 76、109–110、114、118、123、139、144–145、154 和 160、175。〔推断〕据此将 `get_alive / get_death_tick` 放到 `set_queued_death` 前，`send_all_info_events` 放到移除与 Tick 回调前。`is_death_queued` 的具体声明行无锚。八个仅供离线使用的公开辅助方法留在 [offline_events.rs](../scaffold/offline_events.rs)，其中旧名 `has_pending_entity` 转调原名。`player-build` 不带这些方法。

```bash
P=.reference/venv/bin/python
for probe in life_team_oracle windows_life_oracle remote_dispatch_oracle game_recorder_oracle
do
  "$P" "re/tools/$probe.py" --check
done
unshare --user --map-root-user --net bash -ec '
  ip link set lo up
  .reference/venv/bin/python re/tools/life_confirmation_scene.py --check --trace
'
```

## 203. 音频帧的时钟和锁

### 203.1 移动的曲线和一次性队列

〔观测〕Linux 2.0.60 根节点在 `0x3a6b18` 检查音频控制器，`0x3a6b2f` 独占借用，`0x3a6b5f` 共享借用后端，`0x3a6b67` 调 `0x4bfe10`。函数的前两个实参指向音频和后端。`0x4bfe21` 检查后端 `+0x1e0`，没有客户端就返回。[双端追踪](../tools/audio_frame_scene.py)在每帧内记录以下顺序。

| 阶段 | 取模块的 Linux 地址 | 借用与操作 |
|---|---|---|
| 同步音源 | `0x4bfe61 / 0x4bfeb0` | 共享借用函数管理器和时钟。`0x4bff08 → 0x456f80` 查询仍在移动的函数，创建缺失音源，`0x4c030e → 0x4449b0` 清理。暂停也执行 |
| 填缓冲区 | `0x4c03b1 / 0x4c03fc` | 重新取两个模块。`0x4c041e` 读暂停标志，保留时钟 `Rc`，释放时钟借用，仍借用函数管理器。暂停则跳过整段 |
| 一次性音效 | `0x4c0bfd` | 函数管理器的临时句柄和借用都已释放。只共享借用时钟，`0x4c0c7a..0x4c0cc5` 最多启动一个，接着 `0x4c0cd5 → 0x3caef0` 清理 |

〔观测〕第二段先在 `0x4c0505` 取 `get_stream_playback`，缺失则跳至下一项。`0x4c0520` 转型，`0x4c0537` 增加共享数据强引用，`0x4c055e` 加锁。在 `0x4c05d3` 查询余量和 `0x4c0a5d` 提交数组时，合成回放进程的强计数为 2，锁字为 1。`0x4c0a9f` 解锁，`0x4c0aaf` 释放临时引用。`78880407` 的开发库在取播放对象时就持锁，提交时强计数只有 1，还多传了返回报告的隐藏指针。现在两种带符号库都走同一个 `process(&GraphwarBackend)`，手动轨迹、离线报告和读回增益只留在开发工具中。

〔观测〕[原版指令检查](../tools/audio_control_oracle.py)另测四格余量。每格先在 `0x4c09a0` 推进样本时钟，再经 `0x4c09e6 / 0x4c06c8` 查点列与激活刻。只在虚拟机里于确定活动集合后强制走空表分支，四格后时钟位型仍为 `0x3c75c28f`，相位不变，提交空数组。余量零也提交空数组，缺播放对象则不提交。模拟余量为 −1 时 `0x4c05de → 0x4c0e34` 进入 `Result::unwrap` 失败分支，原版位置为 `graphwar_audio_control.rs:430:83`。〔未知〕正常设备是否会给出负余量。未在玩家进程触发失败分支。

### 203.2 从回放按钮到双声道样本

〔观测〕同一 Godot 4.7.2 无头引擎打开合成回放，14 条同刻 `SoldierInfo` 在检查点 tick 20 产生 14 个待播项，调用一次 `pop` 后剩 1 个。101 刻先启动独立的曲线生成器，再启动爆炸。同期到期的死亡音效被清走。150 刻启动火花，175 刻的移除在 176 刻启动 `unpop`。共四次一次性 `play`，增益依次为 0、−15、−15、−5 dB。中途暂停 9 个处理帧，生成器仍在，这 9 帧没有提交样本。

〔观测〕分辨暂停要看时钟 `frozen_now`。原版运行时的空值纳秒字为 `1000000000`，本机 rustc 1.99.1 编译的两份调试库为 `0xffffffff`。暂停时纳秒字小于十亿，时钟强计数在这 9 帧仍然是 2。〔推断〕不同空值与标准库选用的布局有关。此处按 `Option<Instant>` 语义比对，未认定位型相同。

〔逐位〕通过 `0x4c0992 → 0x8a1310 → 0x8a4b10`，在 `0x8a4d01` 取引擎内的 `PackedVector2Array.push_back` 实际目标。两端观测相同的引擎内偏移。核对逐项追加的数组与提交数组的地址相同、数量等于该次可用帧数，并在内存里将左右声道的 `f32` 位串按顺序拼接。下表列出一次独立运行。曲线从 tick 100 激活，首次提交均在 101，暂停期间不补零。

| 路径 | 原版点数 | 有推送的 tick 范围 | 对照版本 | 原版 / 复原双声道帧数 | 两端共有且逐位相同 |
|---|---:|---|---|---:|---:|
| `0`，x 从 −1 到 1 | 214 | 101–107 | 开发 | 4,991 / 4,991 | 4,991 |
| 同上 | 214 | 101–107 | 带符号玩家 | 4,991 / 4,991 | 4,991 |
| `sin(x)+x/2`，x 从 0 到 7 | 952 | 101–131 | 开发 | 11,007 / 12,415 | 11,007 |
| 同上 | 952 | 101–131 | 带符号玩家 | 12,415 / 12,415 | 12,415 |

〔未知〕引擎每次给出的可用帧数随调度变化。开发版在该次曲线对照里多出的 1,408 帧没有对端样本。优化玩家库只比较节点、增益和播放状态。未对比混音器输出、设备延迟或削波。

### 203.3 退出后保留到何时

〔观测〕[退出实验](../tools/audio_exit_scene.py)在曲线刚启动时触发可见的 `ask_exit_play`，直接回到回放列表。原版和两种带符号库的后端连续 221 帧无客户端，队列保持两项，爆炸和未到期的火花节点仍在，曲线播放对象 ID 也没变。重新打开同一回放后旧生成器才移出场景，随后旧播放对象失效。含视频的优化库另做五个界面快照。无客户端时不会继续填充缓冲区，不能由节点仍在推断声音一直持续。

〔观测〕旧开发库 `78880407` 即使没有手动注入轨迹，也会因有队列或生成器改走测试时钟，返回列表第 6 帧旧曲线已消失。现只对显式诊断操作使用手动入口。开发版的 `audio_stop_all` 也会立即清理，不能拿它判断正常退出路径。

```bash
P=.reference/venv/bin/python
"$P" re/tools/audio_control_oracle.py --check
python3 re/tools/test_audio_frame_scene.py
unshare --user --map-root-user --net bash -ec '
  ip link set lo up
  for probe in audio_frame_scene audio_exit_scene
  do
    .reference/venv/bin/python "re/tools/$probe.py" --check
    .reference/venv/bin/python "re/tools/$probe.py" --check --client .gw2-build/client --ui-only
  done
'
```

带符号玩家库需在单独的客户端目录中放入 `cargo build --offline -p gw2-rebuild --lib --features gdext-bindings,player-build` 生成的调试库。用 `--client` 指向该副本，去掉 `--ui-only`，并给 `audio_frame_scene.py` 加 `--player`。

## 204. 三个控件共用的释放逻辑

〔观测〕[注册表](../fixtures/gdext_registration.tsv)里的 Linux 2.0.60 `AxisDrawer / GraphwarAdSwitch / PlayerShowcase` 释放入口分别为 `0x40e780 / 0x40e6e0 / 0x40e7c0`。都先给实例存储 `+0x20` 写 1，再调用 `0x3a1310`。本次含视频的复原玩家库给三个类登记了同一个地址 `0x3b96d0`，符号表只留 `free::<…AxisDrawer>`。旧库 `78880407` 前两个类共享 `0x498650`，各有符号，第三个类用 `0x498bd0`。这些复原地址只描述本次样本。

〔观测〕[注册检查](../tools/gdext_registration.py)在虚拟机中按每个类实际登记的指针调用。构造无借用的存储，两个基类引用共享一个初值为 3 的引用计数。三个类在原版、旧库、当前有视频和无视频的玩家库均置销毁位，引用计数减到 1，依次以 8 字节对齐释放 80 和 40 字节。原版两次调用在 `0x3a13fd / 0x3a1423`，经 `0x9ba5a0 → 0x528070`。本实验拦截内存归还，未测仍有借用时的失败路径或最后一个引用销毁。

〔推断〕复原库可能合并了等价实现，尚未区分由编译器或链接器完成。[符号检查](../tools/gdext_symbols.py)只允许这三个类在自己没有 `free` 符号时，使用同组另一个实际登记到该地址且有名字的入口。自己的具名地址冲突、只有匿名入口或同组外借用均会失败。原版地址表和其他回调的判据保持不变。

```bash
python3 re/tools/test_gdext_registration.py
P=.reference/venv/bin/python
for probe in gdext_registration gdext_virtuals
do
  "$P" "re/tools/$probe.py" --check --player .gw2-build/client/libgw2_rebuild.so
done
```

## 205. 同时回合的取号和激活时刻

〔观测〕[G4c 同时回合](id-lifetime.md#54-双方各发一次再退房)的旧驱动在真人提交后等 240 个渲染帧。沿用这个等待条件、只固定房间输入时，原版机器人提交过 `exp(x)`，复原端提交过 `(-1.94/x)`。分别在激活后 114 和 87 tick 爆炸。另一次两端同为 `exp(x)` 时，退房前一端还在 `ExecutingResults`，另一端已收到第二回合的 `WaitingForFunctions`。只比退出时已有的记录会混入两种差异。

### 205.1 对齐到下一次机器人提交

〔观测〕[双房实验](../tools/paired_turn_scene.py)沿用 `g4c_paired_1turn` 的 A 组开局，每次启动建两房，每人两兵、机器人档位 0、真人提交 `0`。两组分别用 §201 的第 1、2 组搜索输入的前四份，按两房四次搜索依次分配，每次要在独立的工作线程内恰好读取一次。每房提交后等 345 帧。还须实测第二轮 `TurnInfo`、下一次搜索及第三条 `FunctionFire`，并核对两份非空回放的士兵与特效编号。

| 组和房 | 机器人本轮和次轮 | 本轮爆炸距激活的 tick | 换回合距激活的 tick | 通知数 |
|---|---|---|---:|---:|
| 1 第一房 | `exp(x)`、`cos(x)` | 54、114 | 174 | 168 |
| 1 第二房 | `x`、`sin(x)` | 55、55 | 115 | 168 |
| 2 第一房 | `55.18`、`sin(abs(x))` | 54、82 | 142 | 170 |
| 2 第二房 | `x`、`exp(x)` | 55、55 | 115 | 168 |

〔逐位〕每一端内部先检查本机收发对的帧体字节和顺序。跨端对照另取以 `Function` 开头的上行消息和 §200.2 口径的下行通知，后者把两条激活、爆炸及 `QueueDestroyObstacle` 时间换成相对同一激活时刻的偏移。校验每轮截止时间等于发送时的服务端 tick 加 3,600。每端四房合计 674 条归一化通知，分房 JSON 的 SHA-256 与[原版记录](../fixtures/paired_turn_truth.jsonl)一致。此结论不含绝对时刻、姓名、房名、连接号及 `TickReply`，也不比较整份回放字节。

### 205.2 为什么有时相差一拍

〔观测〕Linux 2.0.60 `GraphwarTickHandler::tick` 在 `0x519878–0x51987d` 把对象 `+0x40` 的计数加一。两端均在调用前后核对增量，按线程记最近一次完成的 tick。以开始等待时的 `EndOfTurnInfo`、真人 `FunctionFireRequest`、最后确认 `FunctionsCalculated` 和函数激活定位时间差。只取服务端接收确认后、发出第一条激活前的 `execute_results` 入口（原版 `0x472470`），排除退出时的再次调用。

| 一次实测 | 开始等待 S / C | 真人提交 C / S | 确认 C / S | 执行 S | 两条激活 |
|---|---|---|---|---:|---:|
| 原版 | 59 / 59 | 85 / 91 | 89 / 95 | 95 | 155 |
| 开发版 | 59 / 60 | 86 / 92 | 90 / 96 | 96 | 156 |
| 优化玩家版 | 59 / 59 | 85 / 91 | 89 / 95 | 95 | 155 |

S 和 C 分别是同一条消息在房主和客户端的观测值，使用各自的时钟。〔观测〕差异在收到开局通知时已出现。重复实验在原版也看到过第二行的时序，另一次原版的执行和激活则为 93 和 153。所有实测都满足 `active_tick = 执行时的服务端 tick + 60`。〔推断〕按渲染帧等待会受计算耗时与线程调度影响。〔未知〕没有把每一拍的耗时归到具体函数，也没有证明其他设备或网络延迟下的收发时刻相同。

〔观测〕固定搜索输入仍会遇到另一种顺序。复核 §235 时，第一组第二房的一次 Linux 原版实跑产生了不同的上行与下行摘要，开火士兵、特效编号、激活偏移和下一回合间隔仍与表中一致。〔逐位〕以同组原版复跑的明细为起点，把第二轮真人清空输入的 `FunctionUpdateRequest` 从 11 条上行里的第 9 条移到第 11 条，同时把对应的 `FunctionInfo` 从 168 条下行里的第 166 条移到第 168 条，恰好复现这次实跑的两份完整摘要（前 16 位 `be7b635010aaa575`、`b0f320acaed16460`）。两次移动都跨过了机器人的 `sin(x)` 更新和发射。〔推断〕这与真人输入刷新和机器人结果交错相符。本次仅保存了差异样本的摘要，无法从中恢复线程调度。随后两组各追加四对原版与开发版测量，全部复现原表顺序。严格检查仍比较消息顺序，未为这组差异放宽。

```bash
unshare --user --map-root-user --net bash -ec '
  ip link set lo up
  P=.reference/venv/bin/python
  "$P" re/tools/paired_turn_scene.py --check
  "$P" re/tools/paired_turn_scene.py --check --wire-only --client .gw2-build/client
'
```

## 206. 位置、地形与函数入队时的锁

### 206.1 写函数时保留时钟

〔观测〕Linux 2.0.60 在 `GraphwarFunctionManager::set_function` 的 `0x455e5e` 取时钟，`0x455e85` 读 tick。空修正和非空修正分支都把句柄留在 `rbx`。函数表上锁在 `0x456117`，`0x45638f` 经槽 `0x9bac80` 进入 `0x3d3530` 入队，`0x4563c8` 解锁，`0x4563d4` 才减时钟强计数。

〔观测〕[单独执行原版 81 步](../tools/function_manager_oracle.py)时，构造环境的时钟强计数从 9 起。14 次 `FunctionInfo` 入队时都是 10，6 次 `FunctionActive` 和 7 次 `FunctionPoints` 入队时都是 9。三种写入都持有函数表锁，时钟的 `RefCell` 借用计数均为 0。原有夹具字节未改。

〔观测〕[本机双端房间](../tools/manager_write_scene.py)经真实连接依次送入原文 `x` 与修正后的 `x+2`。两次取得时钟时强计数为 4。开发库 `c549a9c8` 在入队时已降至 3，保存的事件内容仍与原版相同。现在保持时钟句柄到函数作用域结束。原版、开发库和带符号玩家库在入队时均为 4，写入返回后均为 3。对修正前的开发库做负对照，检查器在第一次文本入队处报出 3 与 4 的差异。

### 206.2 写入顺序

〔观测〕下表的解锁和入队地址按各自指令排列。单房共 10 次写入调用。9 次进入事件队列，进入时队列的借用计数均为 −1。另一次在函数尚不存在时设置激活时刻，直接返回。两种带符号复原库均与原版一致。

| 写入 | Linux 解锁 | Linux 入队 | 入队时的数据锁 |
|---|---|---|---|
| 位置 | `0x3c655f` | `0x3c65ad` | 已释放 |
| 清空障碍 | `0x3f1a53` | `0x3f1a35` | 持有 |
| 增加障碍 | `0x3f1840` | `0x3f1884` | 已释放 |
| 破坏障碍 | `0x3f1bd3` | `0x3f1c17` | 已释放 |
| 函数文本 | `0x4563c8` | `0x45638f` | 持有 |
| 激活 | `0x456d10` | `0x456ce1` | 持有 |
| 非空轨迹 | `0x456a51` | `0x4569e1` | 持有 |

〔观测〕排队破坏在 `0x3f20f0` 进入，入队时也未持有数据锁。重复发送一个与待破坏项完全相同的 `DestroyObstacle` 没有再次调用破坏方法。原版与三种复原构建各保存 15 条相同的事件载荷。来包要求的终点 x 为 1，写入回放的是采样结果 `0.9974999999999663`。优化构建只比保存结果。〔未知〕本实验未限定落盘的绝对 tick 或其他线程抢锁时的等待时间。

### 206.3 方法边界与开发接口

〔观测〕[Android 行号](../fixtures/denom_outside.tsv)与 Linux 同模块的 `panic::Location` 记录在三对方法上给出相同先后。`set_position` 的 111、112 在 `get_position` 的 116 前，`clear_obstacles` 的 252、254 在 `add_obstacle` 的 258、259 前，`set_function_active_tick` 的 181、186 在 `set_function_points` 的 192、199 前。〔推断〕按这些互不交叠的行号排列对应方法。行号没有确定函数首行或中间是否还有别的方法。

〔观测〕Linux 在 `0x456983` 区分无轨迹，在 `0x45698c` 区分空数组。macOS 两种架构上[同名入口](../fixtures/macos_symbols.tsv)均无泛型参数。旧开发库有接收 `Vec` 和 `Option<Vec>` 的两个实例，前者只在离线工具和测试中直接使用。〔观测〕本节核验时合并为一个 `set_function_points(id, Option<Vec<(f64, f64)>>)`，调用方传轨迹需包成 `Some(points)`。[后续类型核对](#423-函数轨迹的元素类型与所有权)保留这个可选层，元素改为 `Vector2D<f64>`。

旧接口 `FunctionTable`、独立构造与检查辅助已移到 [function_probe.rs](../scaffold/function_probe.rs)，普通开发构建沿用原导入路径。`player-build` 不再编入该文件。[分发检查](../tools/server_delivery_trace.py)按单一入口跟踪 98 条消息、121 次访问及借用，覆盖 6 次轨迹分派。执行结果的借用对照见 §166 和[取样脚本](../tools/result_scope_trace.py)。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
P=.reference/venv/bin/python
for x in function_manager_oracle function_data_oracle client_function_oracle server_delivery_oracle result_scope_oracle
do
  "$P" "re/tools/$x.py" --check
done
unshare --user --map-root-user --net bash -ec '
  ip link set lo up
  P=.reference/venv/bin/python
  "$P" re/tools/manager_write_scene.py --check
  "$P" re/tools/manager_write_scene.py --check --wire-only --client .gw2-build/client
  "$P" re/tools/server_delivery_trace.py --check
  "$P" re/tools/result_scope_trace.py --check
'
```

## 207. 音频订阅的四个实际方法

〔观测〕§44、§79 的订阅表给出四个闭包对应的方法。[控制器探针](../tools/audio_control_oracle.py)现在还在接收者存活时检查它们。Linux 2.0.60 的 `0x3d1df0` 收到的第二个实参就是方法地址，第三个实参是闭包收到的事件指针。`0x3d1e2c..0x3d1e33` 将接收者和该事件交给方法。

| 订阅名 | Linux 方法 | 向方法直接传入另一类事件时 |
|---|---|---|
| `effect_info_event` | `0x4bf090` | 传状态，`0x4bf0a5` 的判别值检查失败，在 `0x4bf2e1` 触发显式 panic，位置记录 `0x95ea08` |
| `soldier_info_event` | `0x4bf340` | 传状态，仍将 `pop` 排在 tick 0 |
| `entity_removed_event` | `0x4bf480` | 传状态，仍将 `unpop` 排在 tick 0 |
| `game_state_info_event` | `0x4bef20` | 传特效，`0x4bef33` 的检查失败，在 `0x4befbe` 触发显式 panic，位置记录 `0x95e9f0` |

〔观测〕错类对照只在离线入口执行，截获 panic 调用即停。正常分发时，特效从 `+0x20` 读类型、`+0x1c` 读起始 tick。状态回调 `game_state_event` 在 `0x4bef38` 比较 `+8` 与 1（`Setup`），相等才清一次性队列。

〔观测〕复跑 `a55b2e0f` 带符号玩家库的水平回放，24 次 `WeakCaller::call` 的目标为 `on_game_state` 6 次、`dispatch_effect_info` 3 次、两个内层闭包分别 14 次和 1 次。这次仍观测到五种音源依次进入播放状态。复原后四个方法直接接收 `&GraphwarEvent`。测试和手动调试用的 `on_*` 简写、队列说明、布局读取和离线采样器移到 `re/scaffold/`，保留在非玩家构建。

〔观测〕[双端回放检查](../tools/audio_frame_scene.py)在水平和斜曲线各记录 24 次。原版、开发库和带符号玩家库的四个目标均为表中同名方法，各自进程内事件指针始终不变。按“强计数、含隐含项的弱计数、借用标志”记录，订阅闭包入口为 `(1,6,0)`，进入 `WeakCaller` 为 `(1,7,0)`，进入方法为 `(2,7,-1)`，闭包返回为 `(1,6,0)`。优化库只看引擎节点。

〔逐位〕本轮每次在混音前比较两个声道的共同前缀。开发库水平、斜曲线分别为 4,991、12,415 帧，带符号玩家库分别为 4,991、10,879 帧。〔观测〕另一次水平回放两端分别生成 3,583、4,991 帧，前 3,583 帧的位型相同。缓冲区余量随调度变化，不能将长度写成固定值。

〔观测〕旧观察程序在打开回放后跳过六帧，曾漏掉原版 `pop`。现在这六帧也采样，仍在同一时刻按播放键。单次对照在采完 `i == -3` 后插入 `OS.delay_msec(250)`。原版与优化库在 `i=-6..-3` 都看见播放中的 `pop`，`i=-2..1` 都看不到。仍要求完整五种启动记录。〔未知〕未录制设备输出。

复跑实机命令沿用 §203 的隔离环境和构建组合，另执行以下检查。

```bash
.reference/venv/bin/python re/tools/weak_callbacks.py --check --history
.reference/venv/bin/python re/tools/audio_control_oracle.py --check
python3 re/tools/test_audio_frame_scene.py
cargo test --offline --test denom_rest_p4 audio_
```

## 208. 同一类型内的独立行号区间

〔观测〕[具名方法检查](../tools/named_method_order.py)扫描复原端 82 个模块，入口依据为[跨平台索引](../fixtures/name_to_addr_v2.tsv)的 312 个 `outer`。§157 按文件取相邻对，§164 专查旧样本里发生逆序的重叠区间。本节另按同一模块和类型取所有方法对，三者不相加。

- 37 个入口没有明确类型或包含嵌套名，2 个首锚在别的文件（`GraphwarBackend::button_pressed`、`GraphwarPlane::init`）。3 个缺唯一 Android 同名目标（`GraphwarTargetManager::send_all_info_events`、`GraphwarTeamManager::get_most_empty_team`、`ServerBrokerRequestConnectionClient::new`）。
- `MathFunction::remove_offset` 的 `0x4eb86a` 在 `0x4eb830..0x4eb920` 内。`to_string_recursive` 的 `0x4eccb3` 在 `0x4ec160..0x4ed66e` 内。这两处未用作独立 Linux FDE 起点。
- 其余 268 个方法来自 60 个模块、63 个类型。按 Linux FDE 和 Android 同名符号范围分别取本文件的 `panic::Location` 行列集合，逐项相等。还要求复原端同文件、同类型、同方法的函数体唯一，所在行等于 F1 实际落点。覆盖表的文件候选列表可能只列内联来源，例如 `GraphwarReplayPlayer::toggle_pause`。
- 〔观测〕Windows 2.0.60 以 COFF 同名符号及 `.pdata` 独立核对，263 个集合一致。四个方法在这次查找中没有对应符号（特效和服务端连接处理器的 `tick`，函数管理器的两个活动列表查询）。`GraphwarTargetManager::new` 缺少另两端的 `35:24`。

〔观测〕共 1,059 对。最早行相同 13 对，最早行不同但跨度重叠 199 对，均保留未判。其余 847 对中，834 对的两个方法还有 Windows 同样的行列集合。`c4c12639` 在以下四个类型中有 12 对逆序，全部具备三端证据。表中数字为原版行号。

| 类型 | 参与逆序的方法及行号，按原版最早行排列 | 逆序对 |
|---|---|---:|
| `GraphwarBackend` | `process` 79–93、`start_client_to_replay` 173、`subscribe_to_event` 344、`resubscribe_to_events` 350 | 5 |
| `GraphwarClientConnectionHandler` | `get_connection_state` 161、`tick` 190–206、`handle_connected_to_server` 249、`forward_event` 255 | 4 |
| `GraphwarLanBroadcasterV6` | `process` 86、`set_room_info` 141 | 1 |
| `GraphwarReplayPlayer` | `toggle_pause` 244、`pause` 249–250、`is_paused` 256 | 2 |

〔推断〕按这些锚点整理函数次序。原版声明行本身仍未知，跨平台共同内联也会带入同样的行号。〔观测〕调整前后 268 个方法的原版证据和排除项完全相同，847 对中逆序降至 0。〔逐位〕四个文件各自的代码行多重集不变，扫描到的 84、16、23、25 个带函数体定义均能在调整前找到出现次数相同的原文字节。不能据此判断其他函数的次序、行为或全项目完成度。

```bash
P=.reference/venv/bin/python
"$P" re/tools/named_method_order.py --json
python3 re/tools/test_named_method_order.py
for t in backend_frame backend_lan backend_subscription client_connection lan_entry lan_lifetime replay_player
do
  "$P" "re/tools/${t}_oracle.py" --check
done
```

## 209. 六处计时器及其析构副本

〔观测〕Linux 和 Android 2.0.60 在下列 `process` 入口拼好标签、读取 `Instant::now`，存入 `String`、时间和 `always_print = false`。标签内的行号是运行时输出。两端都用受控时钟和预填非零的栈逐项读取。表中“内联”只指正常结束时的计时，异常清理还可调用独立副本。

| 日志标签 | Linux 入口 | Android 入口 | Linux 正常结束 | Android 正常结束 |
|---|---|---|---|---|
| `src/graphwar_play_screen_control.rs:561` | `0x3dcbb0` | `0x3e1ea0` | 内联 | `0x3eabcc` |
| `src/graphwar_lan_broadcaster_v6.rs:78` | `0x457790` | `0x3de310` | `0x45f530` | `0x3eabcc` |
| `src/graphwar_server_broker_handler.rs:94` | `0x4588d0` | `0x48a078` | `0x45f530` | 内联 |
| `src/entity_drawer.rs:585` | `0x4b4b60` | `0x4bb508` | 内联 | 内联 |
| `src/effect_drawer.rs:507` | `0x4e2f80` | `0x43dbf4` | 内联 | 内联 |
| `src/graphwar_function_input.rs:519` | `0x4fd4a0` | `0x4547a0` | 内联 | 内联 |

〔逐位〕[检查器](../tools/time_probe_sites.py)核对直接调用及 GOT 正对照、模板 `0x1b7989` 与阈值 `0x19fdc0` 的引用。Linux `0x3e6750 / 0x45f530 / 0x4da730 / 0x501d50` 各有一个长 `0xdc` 的 FDE。逐条保留 RIP 寻址与外部转移的绝对目标后，53 条指令的其余字节完全一致。〔观测〕八个直接调用点中，LAN 和目录各有两处，另外四个入口各有一处。原有 `0x501d50` 代表 `TimeProbe::drop`，新增的三处只登记为 `L6-time / na:other / drop-glue`。相对 `bf918be0`，全局 `unknown` 从 2,896 降为 2,893，`implemented` 仍为 555，`real-missing` 仍为 244。

〔逐位〕Android 符号表给出同名 `drop_in_place<TimeProbe>` 四份，地址为 `0x3eabcc / 0x458af8 / 0x493518 / 0x4d72f0`。两端共八份各实跑[八组输入](../fixtures/time_probe_drop_truth.jsonl)。拦截 `elapsed`、打印与释放，调用各自原版 `core::fmt::write` 输出到内存。逐项比对静默或打印、打印时的 `f64` 位型及含换行的文本，另核释放参数。空标签零容量不释放，强制输出在零耗时也打印。前三个入口还实跑无客户端、无套接字、无目录连接的返回路径。5,000,000 ns 均静默，5,000,001 ns 均输出标签和 `: dt:0.005000001`。后三个入口的模拟只到首次构造完成。

〔观测〕[场景检查](../tools/time_probe_scene.py)在回环隔离下从菜单进入多人大厅。原版在 `elapsed` 入口按返回地址筛选，复原端在 `Drop::drop` 入口读计时器。每种标签只在第一次人为等待 12 ms，检查真实标准输出。此次开发版及带符号玩家版和对应原版各见前端四处各 25 次，联网两处各 17 次，每个处理调用各有一次对应读数。对照 `bf918be0` 玩家库，实体绘制 26 次、对局界面 25 次、LAN 和目录各 17 次均未计时，特效和输入各 26 次均有计时。附加探针的时机影响次数，验收按逐次配对。现已补上四处，打印直接使用两个参数。

〔未知〕未测真实设备的耗时分布、异常展开时的日志和 Android 界面实机行为。编译时生成标签的源码写法也未确定。

```bash
P=.reference/venv/bin/python
"$P" re/tools/time_probe_drop_oracle.py --check --android
"$P" re/tools/global_triage.py --self-check
"$P" re/tools/test_global_triage.py -k timer
unshare -Urn bash -ec 'ip link set lo up
  .reference/venv/bin/python re/tools/time_probe_scene.py --check --client client'
```

## 210. 局域网公告与玩家构建

〔观测〕§50 的广播器在 Linux `0x457790`、Android `0x3de310` 处理一帧。无效 UTF-8 和 `WouldBlock` 静默。能解码为文本却不能还原为 `GameInfo` 时，原版把收到的文本原样写入标准输出，限于本次读取的 1000 B 缓冲区。其余接收错误先打印再关套接字。发送失败保留套接字并更新广播时刻。三条消息分别标来源行 97、104、126，对应 Linux `0x4579da / 0x457aa7 / 0x457d87` 和 Android `0x3de4c0 / 0x3de554 / 0x3de8b4`。

〔逐位〕[广播器探针](../tools/lan_lifetime_oracle.py)让两份原版执行格式化，在 `write(1, …)` 收取字节。时钟、UDP 和错误码 9 的系统译文 `Bad file descriptor` 由探针给定。两端三条反序列化失败和一条接收错误连时间戳、换行一致。与 `ca366250` 的 38 步相比只有第 22–24、29 步多出标准输出。复原端 Linux 测试另以真实系统错误驱动，忽略墙钟后核对四条消息。

〔观测〕另在 Linux `0x5060d0`、Android `0x46b210` 注入序列化失败，接管合成错误对象的释放。两端打印第 126 行，未尝试发送，保留句柄，末次广播时刻推进到 1,000,000,001 ns。〔未知〕未找到正常房间输入自然触发此分支的样本。

〔观测〕[大厅场景](../tools/lan_output_scene.py)在独立网络空间用两个 IPv6 回环发送端连续排入七包。前六帧依次显示空、空、A、B、B、C，随后出现 C 和 D。同一发送端沿用一行，切到 Global 再返回会重建两行，退出大厅后重进且已刷新空目录时列表为空。退出当帧和新公告先到的情形见 §310。每侧 18 个快照核对文字、人数、锁定、四枚图标与行实例复用，双行顺序按房名归一。两条错误仅在标准输出中出现，未进入本地 `/log` 响应。再让同一端先报锁定旧端口，再报解锁新端口，按加入键时只有新端口收到连接。开发版另保留测试用 `room_address`，原版与玩家版均无此元数据。未测跨主机组播或公网目录。

```bash
P=.reference/venv/bin/python
"$P" re/tools/lan_lifetime_oracle.py --check
"$P" re/tools/check_player_build_isolation.py --check --build
unshare -Urn bash -ec 'ip link set lo up
  .reference/venv/bin/python re/tools/lan_output_scene.py --check
  .reference/venv/bin/python re/tools/lan_output_scene.py --check --player --client .gw2-build/client'
```

## 211. 回放按钮的捕获内容与列表刷新

〔观测〕[回放列表探针](../tools/replay_rows_scene.py)等列表稳定后检查真实按钮。Linux `0x4c6f40` 传入的控制器前两个字给出发送端，`0x4ef560` 传入的按钮在 `+0x38` 存订阅向量。所选行只有一项，表 `0x95f150` 的 `+32` 指向 `0x4c69a0`（§75）。捕获区为 40 B、对齐 8 B。首 16 B 与同一进程控制器的发送端相同，`+16` 为字符串，实读内容为文件名 `9`。

〔观测〕`bcd22ff6` 的玩家版按钮也报告 40 B，但保存了目录 `user://replays/` 和另一个装箱回调，后者才持有 40 B 的发送端与文件名。`ReplayScreenHost::instantiate_replay_row` 现按值接收具体闭包，测试宿主自行装箱。玩家版不再为固定目录分配字符串。带符号调试玩家库和两份优化玩家库（含与不含视频编解码）均在按钮最外层读到发送端和 `9`。开发版保留目录覆盖、路径通知和两个行标记，实际外层 104 B。原版及玩家版行上没有 `replay_path` 或 `replay_file`。

〔观测〕两组各 21 个快照。目录含 `bad`、`9`、`1767225600`、`1234`、`10`、`-1`，本次按这个顺序每帧取一个。非数字名字对应空时间标签，空事件文件 `1234` 占一帧但不建行，局名取最后一次更新，回合上限零替换时间图标。前两行出现后返回菜单，隐藏列表仍继续读完。删除 `1767225600` 再进入，旧行全部替换。按钮按下时重读 `9`，未换文件时下一帧进入对局，原位替换成 `Connecting` 后旧标签保留，下一帧显示回放列表和连接弹窗。实例号仅在各进程内按首次出现排序。

〔观测〕无窗口默认 64×64 下，`PlaneContainer` 高 72，宽在 23 与 56 之间反复变化。[ExtraOptionsHBox](../recovered-src/ExtraOptionsHBox.gd) 的显示条件为 `高 − 宽 / 1.66667 ≥ 40`，分别满足和不满足。两端的前 14 次尺寸与可见性信号相同，随后主动恢复到 1600×900，均能进入播放。常规两组用 1600×900 与 1920×1160。〔未知〕不恢复尺寸时曾见原版异常退出和复原端超时，原因与适用范围见 C-26。

```bash
P=.reference/venv/bin/python
"$P" re/tools/replay_control_oracle.py --check
"$P" re/tools/replay_callback.py --history --check
unshare -Urn bash -ec 'ip link set lo up
  .reference/venv/bin/python re/tools/replay_rows_scene.py --check --check-narrow
  .reference/venv/bin/python re/tools/replay_rows_scene.py --check --check-narrow --player --release --client .gw2-build/client'
```

## 212. 轨迹编号的筛选与顺序

〔观测〕2.0.60 的绘制与音频都先锁定函数表，随后按桶顺序返回实体编号。Linux 和 Android 下列调用点分别进入标准库 `SpecFromIterNested::from_iter`。Mac Intel 保留完整泛型名，绘制侧的外层管理器在该处已内联。

| 用途 | Linux 前端 → 管理器，调用点 → 收集器 | Android 管理器，调用点 → 收集器 | Mac Intel 调用点 → 收集器 |
|---|---|---|---|
| 含淡出 `get_active_functions_on_tick` | `0x4b6339 → 0x456df0`，`0x456e8f → 0x3be540` | `0x489858`，`0x4898e8 → 0x3b4554` | `0x150b46 → 0xe32e0` |
| 无淡出 `get_active_functions_on_tick_no_fade` | `0x4bff08 → 0x456f80`，`0x45701f → 0x3bf620` | `0x4899f8`，`0x489a88 → 0x3b4940` | `0x13fa80 → 0xe3550` |

〔观测〕两种迭代器都是 `Map<Filter<hash_map::Iter<u32, FunctionState>, closure#0>, closure#1>`，两个闭包的父级均为 `GraphwarFunctionManager` 的对应方法。由此更正 [§143 归档](../fixtures/triage_248_audit.tsv) #015、#019 的 `Values` 推测。旧复原端在 `GraphwarFunctionData` 内用单个 `FilterMap`，只核对返回集合无法识别这处差异。现在两个方法在管理器内先筛选再取键，带符号的开发库和玩家库均能核对完整迭代器类型。Linux 两个起点从 `L4-prop` 转为 `na:std-mono / L6-collect`，没有增加游戏函数计数。

〔逐位〕[检查器](../tools/function_collectors.py) 仅在空表写入两组指定哈希种子，再调用原版写入接口。每端分别查询 2 组种子 × 3 种表状态（空、19 条同起点、混合）× 17 个 tick × 2 条路径。Linux 与 Android 同种子的 [204 组结果](../fixtures/function_collectors.jsonl) 中，向量长度、容量及未排序的每个 `u32` 一致。两组种子的满表顺序不同。〔观测〕在收集器入口和回到调用方时锁字均为 1，管理器返回后为 0。覆盖无点列、零点、缺起始时刻、刚好走完及 `30 × (tick − active_tick)` 乘法回绕。214 点从 100 激活时，音频在 108 退出，绘制在 168 退出。

〔未知〕未固定正常启动时各进程取得的哈希种子，无法据此预测任意两局的绝对编号顺序。Rust 回归按当前表的桶顺序核对成员及容量，不在游戏中写入测试种子。类型能确定适配器嵌套，不能确定原文的变量名和写法。

复跑时用带符号的开发库或玩家调试库替换 `--library` 的参数。

```bash
.reference/venv/bin/python re/tools/function_collectors.py --check --library client/libgw2_rebuild.so
.reference/venv/bin/python re/tools/global_triage.py --self-check
cargo test --offline --test function_manager_truth
```

## 213. 已有曲线的编号和删除顺序

〔观测〕绘制器持有的线条表和 §212 中的函数表分开存在。`GraphwarPlane::draw` 先读含淡出的活动编号，再从 `FunctionDrawer` 取出所有已绘制的编号。按第二张表的桶顺序逐个处理，仅删除不在活动集合内的线。Mac 2.0.60 两个架构都保留 `Map<hash_map::Keys<u32, function_drawer::FunctionData>, FunctionDrawer::get_all_functions::{closure#0}>` 的完整类型。Mac Intel `0x150bc3 → 0xe3bd0`、ARM64 `0x12d290 → 0xa2ce0` 均从绘制方法直调。Linux `0x4b63a2 → 0x3bf010` 与 Android `0x4bca18 → 0x3b3324` 在相同位置收集键，`0x4b6418 → 0x498b70` 与 `0x4bca4c → 0x390a2c` 移除线条。历史审计 #018 的 `Iter` 泛称据此细化，转入 `L6-collect`。

〔逐位〕[两端执行器](../tools/line_collector_oracle.py) 用原版初始化和插入代码建表，固定初始种子，替代 Godot 调用。Linux 跑完整 `draw`。Android 从 `0x4bc9c0` 传入真实函数管理器和 tick，执行到 `0x4bcac8`，覆盖活动查询、取键、比对、移除。两个场景初始有 10 或 27 条线，tick 101 各保留 4 或 19 条，168 全部到期，169 再查空表。[六组结果](../fixtures/line_collector.jsonl) 的返回容量与长度相等，编号、移除参数和传给 `queue_free` 的测试句柄按原顺序一致。初始桶宽 48 字节，键位于 +0，句柄位于 +8，颜色位于 +24，已写点数位于 +40。已核对各键和句柄、四个颜色分量位型及点数，未比较填充字节或真实 Godot 对象地址。

〔观测〕正式配置下 `FunctionData` 为 40 字节，`FunctionDrawer` 为 72 字节。调试构建的 Godot 句柄多 8 字节，单独检查。旧复原绘制器以 `i32` 作键，调用前后转换能保留 32 位位型，但开发接口拒收高位为 1 的正整数。现直接传递 `u32`，开发版 `active_function_ids` 改用 `PackedInt64Array`。`curve_on_screen_check.gd` 和 `function_drawer_check.gd` 在真实节点上覆盖 0、`0x80000000`、`0xffffffff` 和越界输入。〔未知〕没有证据表明普通对局曾因旧转换画错曲线，也没有把固定种子下的具体桶序推广到随机启动。

```bash
.reference/venv/bin/python re/tools/line_collector.py --check --library client/libgw2_rebuild.so
cargo test --offline --test plane_drawers_slice2_truth line_reconciliation
godot --headless --path client --script res://tools/function_drawer_check.gd
godot --headless --path client --script res://tools/curve_on_screen_check.gd
```

## 214. 进程参数与用户参数的两次收集

〔观测〕[§60 的启动入口](#60-启动参数与崩溃报告)中，`GraphwarRootNode::user_args` 先把 `std::env::Args` 收进向量。找到第一个完全等于 `--` 的元素后，逐个克隆其后的字符串。没有分隔符时尾部为空。第二次收集的迭代器为 `Chain<Once<String>, IntoIter<String>>`，开头固定为 `graphwar`。这两种完整泛型名可从两个 Mach-O 架构读取。[历史审计](../fixtures/triage_248_audit.tsv) 的 #020、#021 对适配器的猜测（`Skip`、`Map`）由下表更正。两个 Linux 收集器均归入 `L6-startup / na:std-mono`。

| 2.0.60 | `user_args` | 全部进程参数 | 克隆调用点 | 拼接后的参数 |
|---|---|---|---|---|
| Linux | `0x3b5390` | `0x3c0030` | `0x3b55f1` | `0x3bfb50` |
| Android ARM64 | `0x3ab2bc` | `0x3b39e8` | `0x3ab4ac` | `0x3b4b70` |
| Windows x64 | `0x1801d6a80` | `0x180119640` | `0x1801d6cc1` | `0x1801181c0` |
| Mac Intel | `0x120ff0` | `0xe2a10` | `0x121100` | `0xe8600` |
| Mac ARM64 | `0x16515c` | `0xa2140` | `0x16534c` | `0xa7004` |

〔逐位〕[检查器](../tools/root_arg_collectors.py) 在五份机器码上分别执行相同的 [32 组输入](../fixtures/root_arg_collectors.jsonl)。Linux 和 Android 写入运行库的 argc/argv，Mac 替代 `_NSGetArgc`、`_NSGetArgv` 和 `strlen`，Windows 将构造好的 UTF-16 命令行交给 `GetCommandLineW` 桩，保留原版宽字符拆分。覆盖前述 23 组及带空格的程序名、首元素为分隔符、空字符串、近似分隔符、引号、反斜杠、多字节字符和重复值。每个目标的输入字符串均按序读回，克隆源位置依次落在首个分隔符之后（每端合计 98 次）。非空副本不别名原缓冲，最终输出复用拼接输入的字符串缓冲。五端输出字节和元素顺序一致，所有样本的返回容量等于元素数。

〔观测〕旧复原实现按进程参数总数加一预留。例如 `no_separator` 返回一个字符串，原版容量 1，旧版为 4。现保留输入向量、复制尾部并用 `once(...).chain(...)` 收集。`user_args_from` 仍是可传入测试参数的辅助入口。〔未知〕未确定原作者是否另写过被内联的参数助手。没有依据将这些样本中的容量规律推广至不同的 Rust 版本。

```bash
.reference/venv/bin/python re/tools/root_arg_collectors.py --check --library client/libgw2_rebuild.so
.reference/venv/bin/python re/tools/startup_sites.py --check
cargo test --offline --test root_args_truth
```

## 215. 词元替换与变量微调

〔观测〕Linux `FunctionRandomizer::mutate_function` 在 `0x4ee5c9` 把区间、尾段、原向量和替换迭代器交给 `0x3be7d0`。收集器调用 `0x3c7630` 时移除区间的迭代器已经耗尽，替换迭代器仍在。返回时原向量已完成替换，收集结果只含移除的词元。非空时 `0x4ee5ec` 释放该结果，`0x4ee61d` 才把改好的向量交给 `adjust_tokens`。空父代直接采用新片段，跳过切点和收集器。

〔观测〕[入口检查](../tools/mutation_sites.py) 核对 Linux 两个 FDE、调用点、字节摘要和 GOT。Android `0x447788 → 0x3b3d04` 内三处调用 `0x3b9270`，其名为 `drop_in_place<Splice<IntoIter<FunctionToken>>>`。Mac Intel `0x9bb28 → 0xe2d80 → 0xdb3c0`、ARM64 `0xc354c → 0xa2454 → 0x9ab64` 同时保留收集器和析构的完整类型。由此订正 [历史台账](../fixtures/triage_248_audit.tsv) 第 016、029 项的 `Drain` 归属，两项均为库或编译器入口。四个 Linux 析构调用点含清理路径，未人为触发展开。

〔逐位〕[变异探针](../tools/function_mutation.py) 用 `00..1f` 种子连续执行 [128 次调用](../fixtures/function_mutation_truth.jsonl)。Linux 从受控熵源取得线程随机状态，其余四份机器码注入同种子的线程句柄。Android `0x4475fc` 和 Mac ARM64 用 `x8` 返回向量。Windows 用 COFF 定位 `RVA 0x2f820`。上述五份 2.0.60 机器码和 Rust 测试逐次比较结果容量、1,480 枚词元的标签、常数位型及累计游标，末次为 1,565 个 u32。非常数的无效载荷不比。样本含空向量、无可选叶子的非完整表达式，以及父代长 19、20、21 的空切口和实际删除。

〔观测〕Linux 的 51 次区间替换包含 29 次空切口，另 22 次共移除 81 枚词元。5 次空父代直接补齐。微调包含常数 10 次、无叶子 12 次、变量 50 次。`x` 在 `0x4ee8df`、`y` 在 `0x4eec5d` 首次搬移尾段，抽运算符前常数已在选中位置。第二次从同一索引搬移再放入加、乘、除，分别观测到 26、12、12 次。`create_random_region` 在 `0x4ef2c5` 按需扩容并回到 `0x4ef0f0` 写元素。49 次新片段中有 42 次容量与长度不同。旧实现对第 2 个输入给出 13，实测为 16。现逐个追加，微调两次插入，区间替换收集后释放旧词元。

〔推断〕向量移交符合按值传递，机器码中的地址参数不能单独证明源级形参。当时复原侧以 `replace_region` 复用替换分支，后续按 [§530](#530-变异时父代切点与返回槽的顺序) 收回变异方法。〔未知〕上述实验没有测量真实分配耗时对限时搜索和出手选择的影响。

```bash
.reference/venv/bin/python re/tools/function_mutation.py --check --library client/libgw2_rebuild.so
.reference/venv/bin/python re/tools/function_creation.py --check --history
.reference/venv/bin/python re/tools/evolution_search_oracle.py --check
cargo test --offline -p gw2-rebuild --lib mutation_vectors_and_cursor
```

## 216. 战役靶子编号与管理器借用

〔观测〕本节使用内部编号，玩家看到的关号要加一。[回调表](../fixtures/campaign_callbacks.tsv) 的 13 个打靶关中，`level_3` 有三个靶子但无额外布局条件。Linux `0x49f360` 是 `mov al, 1` 接 `ret`。其余 12 关依次共享借用靶子、士兵、位置管理器。单靶的 0、1、2、4、7、12、16 取表中首项。多靶的 6、8、10、13、17 先收集编号，未按编号或坐标排序。

| 内部关号 | Linux 收集器调用点 | Android 调用点 | 第二个路径查询起点 |
| --- | --- | --- | --- |
| 6 | `0x4a1d93` | `0x3f9358` | 最左靶，横坐标相等时保留先遇到的靶子 |
| 8 | `0x4a3eb5` | `0x3fb468` | 表中第一项 |
| 10 | `0x4a5455` | `0x3fc958` | 表中第一项 |
| 13 | `0x4a6495` | `0x3fd948` | 表中第一项 |
| 17 | `0x4a9fc3` | `0x4015a4` | 与 6 相同 |

〔观测〕[检查器](../tools/target_collectors.py) 核对 Linux `0x3bec50`、Android `0x3b3150` 和 Mac Intel `0xe4410`、ARM64 `0xa3420` 的直接调用。Mac 两份镜像各有五个别名，均为 `setup_level_N::{closure#1}::{closure#0}` 映射 `HashSet<u32>::iter` 后收集到 `Vec<u32>`。复原端两种带符号构建逐关核对闭包归属。由此修订[历史审计](../fixtures/triage_248_audit.tsv)第 017 行的 `Keys/Copied` 归属，纳入 `L6-collect`。

〔观测〕Linux 在[原布局样本](../fixtures/campaign_layout_truth.jsonl)中执行这 12 关的 346 次判定，另对每组加入其他玩家的士兵再测一次，共 363 次。记录三处借用计数的写入顺序，确认收集、662 次位置读取和 303 次路径查询时均保持三个共享借用，最后按相反顺序释放。障碍物表在 45,112 次采样中逐次借还。多靶的两种种子下，240 次收集的 544 个编号逐个符合桶遍历顺序。以 `level_6` 为例，第二个靶子移到左边时改查第二项，横坐标与第一项相同时仍查第一项。种子切换后靶子表次序反转，结果跟着表变。

〔推断〕源码用三个 `Ref` 表达此生命周期，保留各自的取号闭包。旧实现读号后没有保留表借用，每次取位置才借还，单靶也构造向量。〔未知〕无法确定原作者使用的局部变量写法。判定探针传入受控路径表，完整生成、重试和对局另由[开场](../fixtures/campaign_open_truth.jsonl)与[回合](../fixtures/campaign_cycle_truth.jsonl)覆盖。

```bash
.reference/venv/bin/python re/tools/target_collectors.py --check --library client/libgw2_rebuild.so
.reference/venv/bin/python re/tools/campaign_callbacks.py --check --history
.reference/venv/bin/python re/tools/campaign_open_oracle.py --check
.reference/venv/bin/python re/tools/campaign_cycle_oracle.py --check
cargo test --offline -p gw2-rebuild --lib graphwar_level_manager::
cargo test --offline --test campaign_open_truth --test campaign_cycle_truth
```

## 217. 回放目录刷新与文件名生命周期

〔观测〕Linux `GraphwarReplayReader::load_games` 从 `0x3d76f0` 开始。`0x3d7715` 把 `0x1bf7d7` 起的 15 字节 `user://replays/` 交给 `0x3e9e80`，后者用 `0x1bfbac` 和 `0x1bfbb5` 取 `DirAccess` 与 `get_files_at`。Android `0x3da190` 在 `0x3da1c0` 调 `0x438550`，在 `0x3da294` 调收集器 `0x3b3f30`。Windows 对应的 RVA 为 `0x18f460`、`0x18f48b → 0xfbfe0` 和 `0x18f5a2 → 0x118e80`。

〔观测〕Mac Intel `0x91f4c → 0xe84e0`、ARM64 `0xbabfc → 0xa6f00` 的符号给出了闭包类型。`load_games::{closure#0}` 在 `IntoIter<GString>` 上逐项映射，收集为 `Vec<String>`。两种复原端调试构建的收集器类型经替换包名后都吻合。读取器现在直接取目录，测试宿主通过 `ReplayFiles::load_games` 更新传入的读取器。离线自由函数 `load_games` 只模拟已有文件名的列表。

〔观测〕[目录探针](../tools/replay_directory.py) 沿用[读取器探针](../tools/replay_reader_oracle.py) 提供的 Godot 边界，在同一个 Linux 原版读取器上依次输入空表、`["b", "", "01", "中", "a", "b"]`、单文件和空表。`0x3d7813` 先复制全部名字，`0x3d7869` 把临时向量交给 `0x3bf8a0`。每个元素在 `0x3bf9da` 格式化，紧接着在 `0x3bfa0d` 析构。`0x3bfa57` 释放非空临时向量后，`0x3d78aa`、`0x3d78c8` 才释放旧名字的分配和旧列表。`0x3d78ce..0x3d78dc` 装入新表，`0x3d78e5` 最后释放 Godot 数组。〔逐位〕四次的文件名字节与输入逐项相同，容量等于文件数。

〔观测〕两端用 Godot 4.7.2、独立新存档和 1600 × 900 窗口连续进入四次列表。第一次目录缺失，`get_files_at` 报一次错，目录仍不存在。第二次目录为空，无报错，两次都能进入空列表。第三次八个文件中，空事件和最后一次把局名清空的两份都无行，另有两个文件同名为 `same` 的对局各占一行。局名依次为 `🐾、中文、same、2、10、same`。删除 `中文` 再进入只少该行。隐藏与点击期间的处理见 §211。

〔推断〕复原端以 `to_vec().into_iter()` 表达上述所有权。〔未知〕原作者的具体写法、各平台文件系统的完整排序规则，以及 Godot 内部引用计数的逐次变化。冻结语料、原版边界模拟与真实目录分别验证，不能用离线名字列表证明磁盘行为。

```bash
.reference/venv/bin/python re/tools/replay_directory.py --check --library client/libgw2_rebuild.so --client client
.reference/venv/bin/python re/tools/replay_rows_scene.py --check --client client
.reference/venv/bin/python re/tools/replay_reader_oracle.py --check
.reference/venv/bin/python re/tools/replay_control_oracle.py --check
GW2_ORACLE_PYTHON="$PWD/.reference/venv/bin/python" cargo test --offline --test replay_reader_truth --test lobby_replay_control_truth
```

## 218. 当前玩家与空士兵名单

〔观测〕[回合列表探针](../tools/turn_lists.py) 在五份 2.0.60 发行映像中调用同名的两个 `GraphwarTurnData` 方法。每份输入为 96 字节回合数据、相同的出场列表、玩家游标与哈希表。表用 Linux 原版 `u32` 哈希、固定键和 40 字节桶构建。下表中 Windows 为 RVA，其余沿用各自工具里的映像地址。

| 映像 | 当前玩家 | 当前士兵 |
|---|---|---|
| Linux x86-64 | `0x4627c0` | `0x4628d0` |
| Android ARM64 | `0x499c74` | `0x499d7c` |
| Windows x64 | `0x4a350` | `0x4a470` |
| Mac Intel | `0x17d380` | `0x17d4a0` |
| Mac ARM64 | `0x83f8c` | `0x8408c` |

〔逐位〕[28 张表](../fixtures/turn_lists_truth.jsonl) 各跑两种模式、两个入口，五份映像合计 560 次查询。返回的 `u32` 编号及顺序、长度和容量均相同。输入覆盖空表、出场表中已找不到记录的玩家、首尾与中间游标、空士兵表、重复的士兵编号、零与 `u32::MAX`。复原端测试按本次哈希桶顺序重标玩家号，直接对照有序结果及容量。没有对输出排序。

〔观测〕顺序模式下，出场表有记录就返回当前玩家，查不到该玩家时士兵表为空。记录存在时，Linux `0x462aa2` 先检查士兵数量，非空才按游标索引。两个查询返回单项时，首次数组扩容到 4。同时模式下，`0x46282c` 调 `0x3c03b0` 按桶序收集**所有**玩家，士兵查询在 `0x46299f` 跳过空名单，其余逐个追加。例如五个玩家各有士兵时，两个返回数组的容量分别为 5 和 8。两种模式都保留了非空名单的索引边界检查。

〔观测〕Linux `0x46338b` 与 `0x4634ab` 经 `0x9bbec8`、`0x9bacb8` 调用上表中的入口。Android `0x499cd8 → 0x3b4df4` 也是收集操作。Mac `0x17d3e7 → 0xe3de0`、`0x83fec → 0xa2eb4` 给出 `Map<Keys<u32, TurnHolder>, GraphwarTurnData::get_current_turn_players::{closure#0}>`。两个调试构建均有同型同归属收集器。Linux [历史第 022 条](../fixtures/triage_248_audit.tsv) 的 `0x3c03b0` 现归 `L6-collect`，函数分母和游戏实现入口数均未改变。〔推断〕用按键映射和逐项 `push` 表达两条路径，原作者是否使用相同的局部变量与分支写法仍未知。

〔观测〕[两次直接开局](../fixtures/turn_empty_start_truth.jsonl) 向 Linux `0x46f690` 提供玩家 4 和 7，各属一队，均无士兵。首轮换人后，顺序模式保留两个空条目，当前玩家为 4，当前士兵为空。同时模式对两人各发一次士兵号 0 的通知，移除后两次查询均为空。`6c00dc92` 在两种模式查询空条目时都会发生越界。另见 §128 的[开局门槛](../fixtures/start_conditions_truth.jsonl)，仅靶子代表两队且无待移除实体时检查可以通过。〔未知〕没有用普通界面建立此布局并连跑地形生成和首次换人，无法据此估计玩家实际遇到的频率。

```bash
.reference/venv/bin/python re/tools/turn_lists.py --check --library client/libgw2_rebuild.so
.reference/venv/bin/python re/tools/turn_manager_oracle.py --check
.reference/venv/bin/python re/tools/turn_initialization_oracle.py --check
.reference/venv/bin/python re/tools/start_conditions.py --check
cargo test --offline --test turn_manager_truth
```

## 219. 开局如何使用线程随机数生成器

〔观测〕2.0.60 Mac 的 `start_game` 先后直接调用取键、`<[u32] as rand::seq::SliceRandom>::shuffle::<rand::rngs::thread::ThreadRng>`、再次取键。洗牌点为 x86_64 `0x1803d0 → 0xddfb0`、arm64 `0x86e70 → 0x145d94`。玩家调试库出现相同的洗牌特化。§81 三个 `Map<Keys<u32, u32>, …>` 的 `SpecFromIterNested` 名称替换 crate 名后，在两种调试库中均能查到，闭包序号均为 0。开发版在 `re/scaffold/server_scope.rs` 适配线程、指定种子或逐字输入，测试通过 `ServerScope::with_turn_words` 调用同一个无参入口。

〔观测〕[turn_shuffle.py](../tools/turn_shuffle.py) 固定 Linux 原版输入表与随机缓冲，拦截 `thread_rng` 返回同一对象，观察调用点、引用计数相对变化、借用计数、锁字和字游标。未运行真实的熵源。

- `0x46fa68` 经 `0x9bb290` 取句柄。此时玩家表共享借用已结束。`0x46fa7e → 0x483290` 洗牌，`0x46fa98` 前已释放句柄，全程未锁回合表。
- `0x46fd8e` 再取句柄，`0x46fda3 → 0x47f700` 读 `u64`，`0x46fdbb` 前已释放。两段计数各为 `N → N+1 → N`。第二段和后续旋转均持锁。
- `0x46fdbb` 取高 53 位，乘 `2^-53` 与队列长度，转整数。每轮 `0x46fe82` 将余下元素向前搬移，`0x46fe62` 已将原队首放回末尾。复原端按次移首到尾。〔推断〕原始 Rust 表达式及局部变量写法仍未知。

〔逐位〕[14 组原版输入](../fixtures/turn_shuffle_truth.jsonl)的 66 次洗牌交换共读 105 个 `u32`，随后各取一个 `u64`，总计移动 25 次队首。零人、一人均跳过交换。七人样本依次消耗 13 和 2 个字，旋转 5 格。四人固定洗牌后给 `2^63−1`、`2^63`、`2^63+2048`、`2^64−1`，依次移 1、2、2、3 格。测试仍按两张表的桶序重标实体，核对字流耗尽、锁内外取数、两次初始化后的出场表与首轮事件。复原端未逐指令比对中间搬移。

〔观测〕用 [GDB 测试入口](../tools/turn_rng_trace.rs) 只计本地 `initialize_players_turns` 内的 `thread_rng` 调用。`2f2cfa39` 未固定熵，单次七人、二十人分别计 12、33 次，旧实现每取一个字就取一次句柄。改后十种人数各 2 次。两次测试未对齐随机输入，不据此推算先手偏差。

〔观测〕在玩家表保留 1、2 而只登记 2 的队伍时，原版在 `0x46fb2d` 仍持锁，连续四次余项为 1、出场表为 `[2]`。探针至此截停。旧复原端跳出了循环。后续在[§365](#365-开局时玩家缺少队伍)复核并移除了这个分支，正常房间的可达性仍有边界。

```bash
export CARGO_HOME=$PWD/.reference/cargo-home CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
cargo build --offline -p gw2-rebuild --lib --features gdext-bindings,player-build
.reference/venv/bin/python re/tools/turn_shuffle.py --check --library "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so"
cargo build --offline -p gw2-rebuild --lib --features gdext-bindings
.reference/venv/bin/python re/tools/turn_shuffle.py --check --library "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so" --rlib "$CARGO_TARGET_DIR/debug/libgw2_rebuild.rlib"
.reference/venv/bin/python re/tools/turn_initialization_oracle.py --check
cargo test --offline --test turn_manager_truth
```

## 220. 名单变化与开局请求的先后

〔观测〕[start_roster.py](../tools/start_roster.py) 从 Linux 2.0.60 `0x4500c0` 构造实际的 20 个房主模块和 88 个订阅。沿用 [server_connection_oracle.py](../tools/server_connection_oracle.py) 的内存套接字、时钟和固定熵，手动送 Tick。保留原版读包、`0x3dee00` 分派、`0x3d3630` 事件循环、地形生成和首轮选择。每个玩家起初都有两名士兵。

[30 间房](../fixtures/start_roster_truth.jsonl)中每间先接入两人或三人。首个连接为房主，最后加入者为移除、断线、减兵或换队的对象。加人、加机器人走房主连接。每项分别在同一 Tick 或下一个 Tick 送开始请求。断线通过末位连接的流结束触发，其他同轮命令用房主的同一条字节流。两种人数各追加三次同轮断线，覆盖两种连接读取顺序及两种首轮归属。

| 开始前的操作 | 两人同轮 | 两人下一轮 | 三人同轮 | 三人下一轮 |
|---|---|---|---|---|
| 断线 | 开 | 停留 | 开 | 开 |
| 房主移除玩家 | 停留 | 停留 | 停留 | 开 |
| 房主减一名士兵 | 停留 | 开 | 停留 | 开 |
| 增加真人玩家或机器人 | 开 | 开 | 开 | 开 |
| 换队 | 停留 | 停留 | 开 | 开 |

〔观测〕表中“开”表示通过 `0x474490` 并进入 `0x466d20 → 0x46f690 → 0x46fa55`。出现 22 次。“停留”表示留在 Setup。主动移除时待移除表先写入 ID，挡住同轮请求。流结束只先入队 `ConnectionRemoved`，同轮检查尚未看到待移除项。两个操作即使按断线在前的顺序分派，首轮也可能轮到即将离开者。此时有 `WaitingForFunctions → CalculatingResults → ExecutingResults`。首轮轮到其他玩家时，本轮排空后仍等待输入。

〔观测〕三人同轮断线的键 4 和 7 产生相同的四个洗牌与起点随机字。玩家桶序分别为 `[95,98,92]`、`[92,95,98]`，出场表为 `[95,98,92]`、`[95,92,98]`。第二格正好在离开的 98 和留在房内的 92 之间变化。单看连接读取顺序或这四个随机字均不足以确定首轮。

〔观测〕147 个 Tick 中，`0x3d3530` 入队时可短暂观测到玩家已登记、队伍缺失。此时入队的是 `PlayerInfo` 83 次、`RemoveTeam` 11 次、`EntityRemoved` 16 次。标签表示当时的队列写入，不代表消息本身造成缺队伍。`0x3d3841` 的 3,393 次出队和上述开局检查点均未出现该缺口。统计含每间房重新执行的接入过程，夹具只按人数和哈希键共享相同的前缀。

复原端以同样的帧驱动服务端，对照 Tick 回调结束及队列排空后的名单、每人兵数、待移除角色、状态和关闭的连接。检查每条事件处理完后仍有队伍。两端均生成地形，复原端单独注入原版开局洗牌和起点随机字，按各自玩家桶序与同队排名换算整张出场表。三人同轮断线按预测首轮选择原版状态序列再检查回调。测试未比较地形、士兵顺序和全部网络字节，未在真实网络测时。〔未知〕其他路径能否在缺队伍时进入洗牌后的循环，见 [C-27](CONFLICTS.md)。

```bash
.reference/venv/bin/python re/tools/start_roster.py --check
cargo test --offline --test server_connection_truth queued_changes
```

## 221. 命令行参数的设置和清理

〔观测〕[参数探针](../tools/argument_helpers.py)用 Linux 2.0.60 原版的 9 段 FDE、完整段摘要和全部直接调用点核对入口。先用 `0x3c262f` 和 `0x9bac98` 验证直接调用与重定位索引。沿用 [§214](#214-进程参数与用户参数的两次收集) 的 23 组启动参数，运行帮助预检及适用的 Root 初始化路径。

| Linux 入口 | 实际路径与对象 |
|---|---|
| `0x3c0a30` | `Args::augment_args` 五次传入单元素的显示名数组，依次为 `BROKER_ADDRESS`、`BROADCAST_PORT`、`LOGGER_PORT`、`SERVER_PORT`、`CRASH_REPORT_ADDRESS`。返回的 `Arg` 在 `+0x158` 保存一个元素。 |
| `0x3c0b00 / 0x3c0be0` | 两个地址字段写 `ValueParser`，三个端口字段装箱 `RangedI64ValueParser<u16>`。〔逐位〕比对 `Arg+0x50` 的写入、移入的 32 B 范围值 `(0,0,0,65535)` 和这次调用其余未改的字节。填充字节不用于推断类型。 |
| `0x3bac20 / 0x3b8b40` | 共 41 次解析。16 次成功在 `0x3aac35` 清理刚交给 `from_arg_matches_mut` 的同一份 `ArgMatches`。20 次普通错误按返回指针和 `+0xdd` 错误种类追到 `Error` 清理，最后释放 224 B、对齐 8。另 5 次帮助或版本提前退出。 |
| `0x3c9280 / 0x3c88c0` | `0x3c1046` 清理传给匹配器的 `Command`。每次顺序析构五个配置项及 `help`、`version`，共 287 个 `Arg`。参数步长 `0x228`，容量 8。另一个步长 `0x2c8` 对应子命令。旧 `struct:sortmono` 规则误认了两处递归。 |
| `0x3b9320` | 解析器和参数构造器的清理分支也有一份 `Command` 析构。本批常规启动没有进入它。另取默认、帮助、版本、未知选项、端口越界五组命令，在各自独立的模拟进程中接管待清理对象，分别调用两个入口。〔逐位〕每组参数地址及各次释放的指针、尺寸、对齐和先后完全一致。 |
| `0x3cca90` | 两份命令析构都清理扩展项。单独传入容量 4、长度 0/1/3 的合成向量，Linux 和两种 Mac 架构只释放有效的装箱元素，底层数组另由外层处理。样本用无自定义析构的虚表，未验证异常展开。 |

〔观测〕Windows COFF 和 Android 符号验证两个方法名，另用默认参数核对 5 次名称设置及 2、3 次解析器设置的顺序。Mac x86_64 的完整泛型名可区分三种实例，arm64 单独核对两种解析器。Mac x86_64 有两份、arm64 有三份具名 `Command` 析构，每份各有两处调用参数析构、两处调用命令析构、一处调用 `Vec<BoxedExtension> as Drop`。〔推断〕Linux 已去符号，表中泛型写法按实参和跨平台具名路径登记。〔未知〕原始编译单元划分和本批未执行的异常路径。

[历史审计](../fixtures/triage_248_audit.tsv)的 `#009/010/014/023–025/031/044` 保留原文，现行 [Linux 台账](../fixtures/global_triage.tsv) 从 `L4-prop` 转出 8 条库入口。另 1 条来自 `L2-struct`，不在 248 条内。9 条均不增加游戏实现数。

```bash
P=.reference/venv/bin/python
"$P" re/tools/argument_helpers.py --check
"$P" re/tools/startup_sites.py --check
"$P" re/tools/check_evidence_ledgers.py --check
```

## 222. 地形采样与布点期间的管理器借用

〔观测〕Linux 2.0.60 的 `0x466d20` 接收生成器和两份带虚表的回调。地形在 `0x466dee` 调用，布局验收在 `0x46716a` 调用。两者各取虚表 `+32` 的入口。[探针](../tools/level_sampling.py)沿用 [§63](#63-关卡开场和普通对局的生成回调) 的回调映射。供给随机字时替换 `thread_rng` 和 `next_u64`，在每次申请时检查前一份引用已归还，每次取字时检查参数为同一对象的 `+16` 且恰好多一个强引用。正态算法仍由原版执行，`exp/log/sincos` 用宿主数学库。

| 原版采样位置 | 观测 |
|---|---|
| `0x3f1e68 / 0x3f1f58 / 0x3f1fa4 / 0x3f2010` | 散布先清空，再取总数。每个障碍按半径、横坐标、纵坐标分别取得句柄。障碍管理器始终处于可变借用。 |
| `0x49f223 / 0x49f3d3 / 0x4a5ee3` | 零基 2、3、12 关先取得障碍管理器，分别在清空与添加时可变借用，抽取半径时无借用。0、1、16 关只清空，地形回调不读随机字。 |
| `0x465b1e / 0x465b75` | 每次放置尝试给 x、y 各取一个句柄，队伍缺失时跳过。每个句柄只读一个字。 |

〔逐位〕[16 组输入](../fixtures/level_sampling.jsonl)包含 3 组空地形、9 组中心障碍、4 组散布。`groups` 每项给出一个句柄的用途与取字路径。`x` 表示选桶，`f` 表示楔形判定，`a/b` 表示尾部的一对随机数，`u` 表示均匀取值。复原端逐个比较句柄内耗字数及 `ClearObstacles / AddObstacle` 的顺序、坐标和半径位型。含同一句柄重试 `xabab` 和重新选桶 `xfx`。另核 19 组单实体与 4 组完整生成。布局尝试 1、3、6、26 次时分别取得 20、28、56、200 个句柄，这四组恰好每个只取一字。

〔观测〕对照强引用数和 `RefCell` 借用标志，扣除容器和驱动各一份常驻引用。`0x466fe1 / 0x4670f1` 放置士兵和靶子时只保留当前名单的额外引用与共享借用。进入验收时两者都已释放。`0x465ae1` 查询队伍后，共享借用持续至布点结束。位置管理器保留一个句柄，`0x465bef` 再取一个。`0x465c32` 枚举位置时有一份共享借用，`0x465ca4` 逐个读取时有两份。查障碍前已归还第二个句柄，`0x465f85` 写位置时独占位置管理器，障碍管理器已释放。

〔推断〕据调用边界，复原端将测试用的取数回调移到开发版 `ServerScope::with_level_words`。正式入口 `generate_level_custom` 接受两个无参回调，`generate_level`、`generate_terrain`、`generate_obstacles`、`place_entity` 均不再要求取数参数。离线种子与参数查询留在 [level_catalog.rs](../scaffold/level_catalog.rs)。〔未知〕原作者取句柄的具体 Rust 表达式。实验没有证明旧写法在同一字流下必然产生不同地图。

```bash
P=.reference/venv/bin/python
for t in level_sampling level_generator_oracle obstacle_manager_oracle normal_oracle campaign_callbacks campaign_open_oracle
do
    "$P" "re/tools/$t.py" --check
done
cargo test --offline -p gw2-rebuild --lib graphwar_level_
GW2_ORACLE_PYTHON="$P" cargo test --offline -p gw2-re --test level_generation_flow_truth --test obstacle_manager_truth
```

## 223. 关卡回调的两个入口

〔观测〕复核 [§63](#63-关卡开场和普通对局的生成回调) 的每处 `generate_level_custom` 调用，把 [44 个闭包实参](../fixtures/campaign_callbacks.tsv) 和 [44 张表](../fixtures/level_shims.tsv) 按关卡、角色对应。Linux `0x466d62/0x466d6b` 从两张表的 `+32` 取闭包体，`0x466dee` 调地形，`0x46716a` 调布局。`+24` 为对应的 `FnOnce::call_once` 虚表适配入口。每个版本的 44 张表在这两个槽位分别指向 33 个地址。普通房间与战役第 0–20 关各有一对表。布局 22 个入口不同，地形有 11 个入口，其中三组分别为 `4/20`、`5/9/11/14`、`6/8/10/13/15/17/18/19` 共用。

〔观测〕Linux 校验调用前的两次取址、表内布局、全部消费入口的 FDE 和完整指令。20 个直接尾跳，7 个复制单个捕获后调用，5 个克隆弱引用后带最小障碍数跳转到 `0x466c40`，还有第 3 关的无捕获真值。先用 `0x3c262f → 0x4eb9d0` 与 `0x3c30c1 → 0x9bac98 → 0x3c2530` 作阳性对照，扫描中这 33 个入口只见 44 个 `+24` 重定位，未见直接调用或直接 RIP 引用。Windows `0x1800d7840` 的调用方将两张表放入 R8、`[rsp+0x20]`，COFF 可核对父方法及适配入口。Android 有具名 `vtable.shim`。macOS 两架构有完整的父方法、闭包序号和消费入口名。各端的分组及捕获大小、对齐均相符。以上均取 2.0.60，Windows 为首选 VA。

〔观测〕[历史 248 条](../fixtures/triage_248_audit.tsv) 的 `#117/119/176–206` 原已判为适配代码。本次以调用点和具名符号复核，保留归档原文。以下六处具体归属按零基关号订正。例如 `0x4a7ec6` 的布局表 `0x95d0c0` 指向 `0x4af550/0x4a8320`。下一关 `0x4a8d30` 的布局闭包体才是 `0x4a91b0`。

| 归档序号 | 消费入口 | 角色 | 旧表关号 | 调用点关号 |
|---|---|---|---|---|
| 176 | `0x4af550` | 布局 | 16 | 15 |
| 182 | `0x4af5e0` | 布局 | 17 | 16 |
| 184 | `0x4af600` | 地形 | 17 | 16 |
| 195 | `0x4af6f0` | 布局 | 15 | 14 |
| 199 | `0x4af730` | 布局 | 18 | 17 |
| 206 | `0x4af7d0` | 布局 | 19 | 18 |

〔观测〕在独立 Linux 模拟实例中各跑一次原始调用和一次受控替换。后者只在交参时让寄存器指向私有表，把对应 `+24` 地址填入副本的 `+32`。普通投票开局、21 个战役开局、第 4 关跳过 27 字后重试 61 次布局，共 23 对。每条路径调用地形 39 次、布局 106 次。原始运行没有进入消费入口，替换组的 145 次命中与角色顺序相符。两组战役的布点、重试决定、采样摘要、事件和下一随机字相同，普通开局的三次投票事件流、状态快照和下一随机字相同。普通地形适配体直接跳转，比较前另核对并剔除 `0x466c20` 外层计数。这个实验不证明原版正常运行会选择消费入口。

〔观测〕现行 `L6-level-once` 把这 33 个起点从 `L5-region` 单列为 `na:other / vtable-shim`。`real-missing` 余 194 条，`implemented` 仍为 555，冻结 527 分母不变。复跑下列命令。

```bash
P=.reference/venv/bin/python
"$P" re/tools/campaign_callbacks.py --check
"$P" re/tools/level_shims.py --check
"$P" re/tools/global_triage.py --check-entries
"$P" re/tools/check_evidence_ledgers.py --check
```

## 224. 普通房间的路径与重排

〔观测〕Linux 普通布局使用 `0x957fa8 + 32 → 0x4661a0`。`0x4661c4..0x4661da` 让容器弱引用计数增加两份，`0x466207` 计算路径。`0x466211..0x46624d` 先取士兵管理器并共享借用，再取队伍管理器。`0x46636b` 逐个士兵查队伍，`0x4664c1` 逐行查队伍，检查时队伍表的借用计数为 1。`0x46656d` 处理首个缺失目标，`0x46657a` 保存跨队结果，队伍借用计数回到 0。

〔观测〕两队士兵数相等时，`0x4666d0/0x466860` 按两份士兵编号的顺序查路径表，先一队后另一队，空表跳过散列。即使跨队已失败，`missing_cross` 仍查 `2,1,3,4`，队内计数为 `2/1`。`0x4668f3..0x466913` 判断差的绝对值能否落在较大数的百分之一以内。`0x466962..0x46697e` 依次释放队伍句柄、士兵借用和句柄，然后清理路径表及两份弱引用。`0x466ab7` 合并结果。复原端将判定放回 `generate_level` 的第二个闭包，删除独立的 `accept_level_paths`，保留两份弱引用的生命周期。〔未知〕仅凭传参不能区分路径计算器是直接借用弱引用，还是含单个弱引用字段的对象。当前保留前一种签名。

〔逐位〕[20 组受控路径表和 5 次开局](../fixtures/level_balance.jsonl) 的对拍范围是普通验收的布尔值及每次验收时暂存的 `PosInfo` 数。Linux 在 `0x467530` 边界提供路径表，保留原版队伍、士兵、验收和队列代码。复原端只在单元测试里对路径表作同样替换，走正式开局重排流程。原版散列表遍历顺序、队内计数寄存器和借用计数另在原版探针内核验。没有要求两端持有相同的散列种子。

〔观测〕连接 11 的玩家有一名士兵 172，连接 12 旁观，靶子 175 归另一队。原版投票开局时让靶子前几次只能到自己，最后一次能到士兵。拒绝 `0/1/4/5/6` 次分别得到 `[2]`、`[2,4]`、`[2,4,6,8,10]`、`[2,4,6,8,10,2]`、`[2,4,6,8,10,2,4]`。两次地形的分界在连续五次失败之后。每次结束后生成器只提交最后一块地形上的事件。包含后续同步的原版投票事件流中 `PosInfo` 总数分别为 `4/6/12/4/6`，不能直接当作尝试次数。此处为受控样本，不据此推算真实对局中的重试分布。

```bash
P=.reference/venv/bin/python
for t in level_balance campaign_open_oracle level_generator_oracle state_callbacks_oracle level_shims
do
    "$P" "re/tools/$t.py" --check
done
cargo test --offline -p gw2-rebuild --lib graphwar_level_generator::generation_flow_tests
```

## 225. 业务 HashMap 构造次序与生命周期对照

〔观测〕在 Linux 2.0.60 中定位 `RandomState::new::KEYS` 唯一 TLS GOT 槽 `0x9ba778`（`dtpoff=0x1e0`，零 Local Dynamic 引用）与 7 个 `__getit` 入口，共提取 **54 个 FDE、75 处 `k0` 写回点**（34 个 `graphwarrust` / 52 写回点 + 20 个第三方/依赖）。[hashmap_order_scene.py](../tools/hashmap_order_scene.py) 在目标库首个 `getrandom(16)`（`.init_array` 期）即完成挂钩，对原版全部 75 处、复原 debug 全部 `<RandomState>::new::{closure#0}` 及复原 release `player-build` 动态提取的全部 `k0` 写回 FDE（`--no-default-features --features player-build` 为 62 FDE / 82 处写回点，含默认 `video-codecs` 为 63 FDE）插桩，在每条线程上要求实录 `seed_k0` 且从序号 `0` 起严格守恒（`k0_before[i] == k0_after[i-1]`，零缺口）。同时单独挂钩 `GraphwarBackend::resubscribe_to_events`（Linux `0x514d80`）以仅放行 `resub:*` 块的多重集置换（`GameClient`/`GameRecorder`/启动 `sub:*` 严格按序校验），并由未内联的 debug 追踪与纯 Rust `ThreadHashProbe` 回归按具体键值类型校验 `BanList`、`ServerConnectionHandler`、`LifeData`、`EntityDrawer` 与 `TextureLoader` 12 表字段序（release 追踪负责守恒、FDE 级位置与零开发诊断隔离验证）。全部 34/34 个 `graphwarrust` FDE（52/52 写回点）及 9 组多表结构体映射双向校验入库于 [hashmap_order_ledger.tsv](../fixtures/hashmap_order_ledger.tsv)（177 行：`137 server_p1 + 29 main_startup + 3 client_room_open + 8 runtime_dynamic`）。

〔观测〕**正负对照（`e32f26d2` 前后）**：先以隔离 worktree 构建修复前 `bb59f580` 与修复后 `e32f26d2` 验证方法灵敏度。`bb59f580` 在 `p1_mid` `server#1` 上为 96 对原版 137（零守恒缺口），序号 51 直接检出原版 `sub:new_connection_event` 对复原端 `GraphwarSoldierManager::new` 偏移（首局站位 `[230,234,231,233]` vs `[233,230,231,234]`，先手 `232` vs `229`）；`e32f26d2` 后 `server#1` 恢复 137==137，序号 `2..136` 全部对齐，同时暴露此前被掩盖的序号 `[0,1]` 颠倒。

〔观测〕**两处生产实现差异及单变量复验（五平台 2.0.60 交叉核验）**：

| 差异点 | 五平台原版（2.0.60） | 复原端原行为与修正 | 单变量前后对照 |
|---|---|---|---|
| 服务端装配 `[0,1]` | `EventHandler` 先于 `ModuleContainer`（Linux `0x450233→0x450273`，Win `0x170df7→0x170e37`，Android `0x483630→0x48366c`，macOS x64 `0x039963→0x0399c7`、arm64 `0x14fac4→0x14fb00` 同序） | `src/graphwar_game_server.rs` 统一 `GameServerData::new` 先建 `EventHandler` 后建 `ModuleContainer`（覆盖 `run_server` 与离线全服测试） | 全部已测服务端线程（9 场景 15 房 + 修正后双进程远端加入 `server#1=140/140` 等）序号 `0..N` 差异 `2 → 0`，`search#*` 不变；纯 Rust 回归测试直验 `k0` 序号与 113 项 `assemble` 建表 |
| AI 普通模式超限重置 | `len > limit` 在父/子两分支调 `MathFunction::new("0")`（Linux `0x51ba93/0x51beff→0x4ed670`，Win `0x138073/0x1384bc`，Android `0x412da4/0x413080`，macOS x64/arm64 同） | `src/graphwar_function_evolutionator.rs` 改调 `MathFunction::new("0".to_owned()).into_tokens()` | `p3_paired_turn` `search#1..4` 由 `159×4` 精确对齐 `282/333/297/327`；tier-3 `p3_bot_case1`（`31,862`）与 `p3_bot4_rematch`（`31,316`）全 63,178 项零差异；tier-3 微分方程 `search#1/#2` `4,100==4,100`；`bot_opening_scene.py --check` 4/4 通过 |

〔观测〕**四类归因、11 场景真值夹具与对拍器加固**：[hashmap_order_truth.jsonl](../fixtures/hashmap_order_truth.jsonl) 由 release `player-build` 与原版对拍生成，覆盖优先级 1–5 共 **11 组**守恒实测：7 组默认场景（`p1_mid`、`p2_team_swap`、`p3_paired_turn`、`p3_diffeq_fire`、`p4_same_room_skip`、`p4_campaign_switch`、`p5_client_screens`）、2 组 tier-3 普通模式搜索（`--include-tier3`：`p3_bot_case1`、`p3_bot4_rematch`）以及 2 组可复跑扩展场景（`--include-extended` / `--all`：`p3_diffeq_tier3` 的 `server#1=165/165, search#1/#2=4,100/4,100, main=214/214, non_rx=175/175` 与 `p2_two_process_remote` 双进程远端加入的 `host server#1=140/140, main=192/192`、`remote main=270/270`，均零守恒缺口、零轮询剥离、零差异），命中 34/34 个 `graphwarrust` FDE 与 7/20 个第三方 FDE（含 `.init_array` `ClassIdCache::new` `0x8bbf90`）。为满足单文件体积治理与验证可靠性，[hashmap_order_scene.py](../tools/hashmap_order_scene.py) 已按职责拆分为 6 个 `< 40 KB` 模块（`hashmap_order_{static,analysis,scenarios,runner,truth,scene}.py`），并落实三项硬护栏：(1) 严格校验 `--only` 选择器（未知/空串/重复/部分漏命中/缺 `--include-tier3` 或 `--include-extended` 均以非零退出）并断言实际执行集与请求集全等；(2) 严格隔离 `--write` 与 `--check`（禁止同次 `--write --check` 自证），禁止部分选集、非 `--strict-main` 调试产物或低档位覆写缩减既有真值文件，加载与写入均校验 schema 与不变量，写入走同目录临时文件 + `fsync` + 目录 `fsync` + 回读校验 + `os.replace` 原子替换；(3) 在原版（Linux `0x4f2200`）与复原 debug/release 双侧挂钩 `GraphwarFunctionInput::force_update_cb`，将 `strip_validated_regex_triples()` 严格收紧为主线程、已证轮询 phase 白名单（`p3_bot_case1` 仅 `m1_play_active`、`p3_bot4_rematch` 仅 `m1_play_active`/`m1_endgame_popup`/`m2_same_room_start`；其余 9 场景零剥离）、`polling_rx=True`（且 `resub=False`）调用上下文、序号连续且不跨 phase 边界的完整三元组（任一连续 regex 簇含畸形/多余元素则整簇零剥离），保留全部业务 `FunctionInfo`（`polling_rx=False`）与启动/非轮询三元组供逐项与段级 phase 守恒比对（离线单测 `test_hashmap_order_scene.py` 扩展至 27 条，覆盖全部 5 组 D3 正负对照、跨 phase 瞬移负对照及 D1/D2/D4 边界）。11/11 场景的 `server#*`（17 线程）、`search#*`（10 线程）及主线程非 regex 业务容器（9 组非轮询场景连同全部 regex 三元组逐项一致）均零差异。除上述 2 处生产差异外，其余差异分属：(a) 开发版主线程额外项（17 张开发节点 `gdext` 注册 + 36–69 张 `#[cfg(not(feature = "player-build"))]` 诊断表，`player-build` 为 `0`）；(b) 上游 `gdext` 版本与构建配置差（原版 32 vs `gdext 0.5.5` release `player-build` 27；debug 构建开启 `safeguards strict` 另增 1 张 `base_weak_initialization` 校验集，故 debug 开发版共 `27 + 1 + 17 = 45` 张）；(c) 墙钟/调度差（主线程 `resubscribe_to_events` 19 项排列、tier-3 搜索等待期间 `GraphwarFunctionInput::force_update_cb` 轮询的 `[GroupInfo, DfaCache, DfaCache]` 三元组计数差，以及提前退房时未等待的后台搜索线程进度）。〔未知〕13 个未命中的第三方 FDE（`0x543f20..0x8d3b20`）、异常展开及真实公网 Broker/多人并发网络时序未测。

```bash
P=.reference/venv/bin/python
PYTHONPATH=re/tools "$P" -m unittest discover -s re/tools -p test_hashmap_order_scene.py -v
"$P" re/tools/hashmap_order_scene.py --static-check
"$P" re/tools/hashmap_order_scene.py --check
"$P" re/tools/hashmap_order_scene.py --client <player-build> --all --strict-main --check
cargo test --offline -p gw2-re --test hashmap_order_truth
cargo test --offline -p gw2-rebuild game_server_data_new_constructs_event_handler_before_module_container
```

## 226. 194 条启发式候选的六组逐地址实证清底

〔逐位/观测〕本轮对 `re/fixtures/global_triage.tsv` 此前保留的全部 **194 条** Linux `real-missing` 启发式候选（`117 L4-prop + 77 L5-region`，对应历史归档 [triage_248_audit.tsv](../fixtures/triage_248_audit.tsv) 中除 3 个 `L6-entry` 游戏入口与 51 个既有 `L6-*` 库/编译器入口之外的其余 194 行）按 6 个互不重叠的分组逐地址独立取证，并经独立反向审计与对抗复核后合入 `re/tools/global_triage.py`（`L6-audit194-g1..g6`）。本次集成不修改历史 `triage_248_audit.tsv`、不放宽 `global_triage.py` 启发式规则（`VOL_CAP` / `struct_na` / `GAME_STRONG`）、不改动冻结分母（`13,263` `.text` 起点与 `527` `function_coverage.tsv`）与 `src/*.rs`。

| 分组层 | 条数 | TSV 证据档位 | `cls / sub` 分布 | 台账与可复跑校验器 |
|---|---|---|---|---|
| `L6-audit194-g1` | 25 | 25 `观测`（明细限定 `逐位[Linux stub+Unicorn TypeId+vtable]`） | `na:std-mono / spec-any-type-id`（25） | [audit194_g1_typeid.tsv](../fixtures/audit194_g1_typeid.tsv) · [audit194_g1_typeid.py](../tools/audit194_g1_typeid.py) |
| `L6-audit194-g2` | 28 | 28 `观测` | `na:other / drop-glue`（26）、`na:std-mono / spec-drop`（2） | [audit194_g2_mgrdrop.tsv](../fixtures/audit194_g2_mgrdrop.tsv) · [audit194_g2_mgrdrop.py](../tools/audit194_g2_mgrdrop.py) |
| `L6-audit194-g3` | 17 | 17 `观测` | `na:other / dup:ghidra-split`（17） | [audit194_g3_fdesplit.tsv](../fixtures/audit194_g3_fdesplit.tsv) · [audit194_g3_fdesplit.py](../tools/audit194_g3_fdesplit.py) |
| `L6-audit194-g4` | 33 | 33 `观测` | `na:other / drop-glue`（15）、`na:std-mono / mutex-guard-drop`（12）、`na:std-mono / spec-drop`（2）、`na:other / vtable-shim`（2）、`na:std-mono / spec-rc`（2） | [audit194_g4_dropmutex.tsv](../fixtures/audit194_g4_dropmutex.tsv) · [audit194_g4_dropmutex.py](../tools/audit194_g4_dropmutex.py) |
| `L6-audit194-g5` | 23 | 23 `观测` | `na:std-mono / spec-hash`（23） | [audit194_g5_hashbrown.tsv](../fixtures/audit194_g5_hashbrown.tsv) · [audit194_g5_hashbrown.py](../tools/audit194_g5_hashbrown.py) |
| `L6-audit194-g6` | 68 | 68 `观测` | `na:gdext-glue / godot-core`（16）、`na:std-mono / spec-hash`（14）、`na:other / spec:serde-json`（9）、`na:other / third-party`（7）、`na:std-mono / spec-std`（6）、`na:std-mono / spec-fmt`（3）、`na:std-mono / spec-tls`（3）、`na:std-mono / spec-net`（2）、`na:std-mono / spec-from-iter`（2）、`na:other / drop-glue`（2）、`na:other / macro-derive`（2）、`na:std-mono / spec-io`（1）、`na:std-mono / spec-sort`（1） | [audit194_g6_libs.tsv](../fixtures/audit194_g6_libs.tsv) · [audit194_g6_libs.py](../tools/audit194_g6_libs.py) |
| **合计** | **194** | **194 `观测`**（G1 25 条在明细中显式限定 `逐位` 范围） | `na:std-mono = 98`、`na:other = 80`、`na:gdext-glue = 16` | 零重叠、零遗漏，6/6 校验器 + 10 项负测试全通 |

〔观测〕**7 桶精确对账（`194 = 159 唯一具体类型 + 18 完整闭合 ICF 集合 + 17 G3 分段`）**：反向审计证伪了初版 `54dd8e84` 所谓“186 条精确指认”口径（当时混入了 17 条 G3 非入口分段、10 条多类型 ICF、`#209` 假阳性、`#061` 隐蔽 4 路 ICF 与 `#034` 不实 ABI 等价）。订正后 194 条精确划分为：① 外层库/编译器/分段身份确认 `194 / 194`；② 唯一具体类型 `159` 条（G1 25、G2 26、G4 22、G5 20、G6 66）；③ 完整闭合 ICF 集合 `18` 条（G2 2：`#053/#218`；G4 11：`#028/#030/#077/#078/#080/#082/#143/#231/#233/#236/#244`；G5 3：`#167/#172/#173`；G6 2：`#061/#149`）；④ 部分候选 `0` 条；⑤ 内层类型未知 `0` 条；⑥ G3 FDE 内非入口切段 `17` 条（`dup:ghidra-split`，`0/17` 为合法内部入口）；⑦ 需退回 `real-missing` 候选池 `0` 条。

〔观测〕**反向审计与对抗复核的关键订正**（`triage_248_audit.tsv` 保持逐字节只读存档，所有订正记入六组新台账）：

- **G1（25 条，TSV 单格 `观测`，明细限定 `逐位[Linux stub+Unicorn TypeId+vtable]`）**：25 个 `RefCell<M> as core::any::Any::type_id` 14 B stub 经 Unicorn 实跑输出 16 B `TypeId`、`.rodata` 与 `pcmpeqb` 对拍、负对照虚表互换拦截均属 `逐位`；但无符号 Linux 与类型擦除端对具体模块类型 `M` 的绑定依赖跨平台注册序（`20+22+1+1`）与 `vtable[0]` 析构符号对应（128 位 `TypeId` 哈希随构建变化），故单格 `evidence_grade` 统一标为 `观测`。Android 与 Windows 均升至 **25/25 逐项绑定**（22 个唯一 `drop_in_place<RefCell<M>>` 符号 + 3 个 80 B ICF 模块 `{Player, Rank, Soldier}` 经注册序与紧邻前导 `<M>::new` 构造调用逐一钉死；Windows `GraphwarServerConnectionHandler` 为 144 B、Unix 为 136 B）。
- **G2（28 条，`观测`）**：保留 `#046 0x3cd220`（`IntoIter<EventInfo>::drop`）与 `#224 0x50be00`（`VecDeque<GraphwarEvent>::drop`）订正；纠正 `#222` 调用方 `0x509760` 误标（旧误写为 `drop_in_place<Result<EventInfo, serde_json::Error>>`，实为 `VecDeque<GraphwarEvent>::push_back` = G6 `#223`）；四平台实证 `GraphwarBackend` 选项析构链 `0x3b7dd0`（连续 `lseq + lseq`：`0x3b76c0` 判别字 `4` → `Option<GraphwarGameServer>`、`0x3b7550` → `Option<GraphwarGameClient>`、`0x3b7920` 判别字 `2` → `Option<GraphwarReplayPlayer>`、`0x3b7ac0` → `Option<GraphwarLanBroadcasterV6>`），并将 `row_sq` 下限由 `0.44` 提至 `0.85`。
- **G3（17 条，`观测`）**：统一归为 `na:other / dup:ghidra-split`（`attributed = fragment`），补充原始字节 `rel8`/`rel32`/`jcc32` 与 RIP 相对 `lea` 扫描（双阳性对照 `0x4eb9d0` 与 `0x9585f8`）、全 ELF 8 字节指针扫描及 12 个父 FDE 内 0 非 GOT 间接跳转，确认 `0/17` 为合法内部入口。
- **G4（33 条，`观测`；原 8 条未决条目已全部闭合清零）**：
  - `#217`（`0x5010f0`）：订正为唯一具体类型 `core::ptr::drop_in_place<Box<dyn for<'a> FnMut<(&'a str,), Output = ()>>>`——全部 8 个调用方的 21/21 处展开点均有配对正常路径经 `0x4098f0`（`Gd<GraphwarButton>::bind_mut`）、`GOT[0x9ba7f0]→0x460c20` 扩容向 `GraphwarButton::subscribers`（`[btn+0x38]`、`len@[btn+0x48]`、`GOT[0x9ba7e8]→0x8ca920`）推入闭包（同步纠正旧草稿 `[btn+0x40]` 误写）。
  - `#028`（`0x3c75e0`）：闭合 **2 路 ICF** `{GraphwarTeamData, GraphwarPlanePosData}`（7 调用方 / 8 调用点，含 `0x3c2bc0` `[rsp+0x50]` TeamData 与 `[rsp+0x158]` PlanePosData）。
  - `#030`（`0x3c7b90`）：闭合 **6 路 ICF** `{FunctionData, LifeData, PlanePosData, TurnData, TeamData, ObstacleData}`（17/17 直接调用点经 LSDA 着陆点 CFG 可达性核验；4 个 `ShotCalculator` 虚表由 `src/graphwar_shot_calculator.rs` `panic::Location` 精确行号 `0x952d70:416`、`0x952d90:299`、`0x952dd0:410`、`0x952e30:181/229` 钉定）。
  - `#077`（`0x45e530`）：闭合 **3 路 ICF** `{ConnectionState, Option<TcpStream>, bool}`（7/7 直接调用点经 CFG 可达性核验；`ConnectionState` 由 `0x459840`/`0x45a340` 访问 `ClientConnectionHandler +0x48` 1 B `[r+0x15]` 钉定）。
  - `#078`（`0x45e580`）：闭合 **4 路 ICF** `{bool, GameInfo, Option<ServerBrokerRequestConnectionClient>, Option<TcpStream>}`（5 调用方 / 6 调用点逐点钉定）。
  - `#082`（`0x45ef10`）：闭合 **4 路 ICF** `{FunctionData, LifeData, GameInfo, Option<ServerBrokerRequestConnectionClient>}`（17/17 直接调用点经 CFG 可达性核验）。
  - `#231`（`0x520af0`）：闭合 **5 路 ICF** `{FunctionData, LifeData, PlanePosData, TurnData, TeamData}`（8/8 调用点：`0x51a750` `0x51b36a/0x51b42d` 与 `0x51d080` `0x51e95c` 为 `FunctionData`；`0x51eb90` 5 处覆盖全 5 类，其中 `0x51fafa` 由展开着陆点 `0x51f9ed → 0x51f9f5: call 0x5210b0 (drop_in_place<GraphwarTurnData>) → jmp 0x51faf3 → 0x51fafa` 证明为 `TurnData`）。
  - `#236`（`0x521340`）：闭合 **5 路 ICF** `{FunctionData, LifeData, PlanePosData, TurnData, TeamData}`（15/15 直接调用点经 CFG 可达性核验，且由 `0x51eb90` `src/graphwar_function_evolutionator.rs` `panic::Location` 行号 `0x962db8:67`、`0x962df8:69`、`0x962dd8:70`、`0x962e18:71`、`0x962e38:72` 逐一钉定）。
- **G5（23 条，`观测`）**：23 个 `hashbrown::map::HashMap` 单态化入口全部核验元素步长、对齐、SipHash-1-3、macOS 精确 ICF 集合与助记符相似度（`>= 0.70`）、Android `.symtab` ICF 计数及全部 **35** 个含 `src/*.rs` `panic::Location` 的调用方；独立负测试对同体 `#172 ↔ #174` 直接调用真实 `_verify_closed_callers` 拒绝互换。
- **G6（68 条，`观测`）**：`Ctx.pin` 强制 `len(demangle_all(mac)) == 1` 消除隐蔽 ICF，并推翻/订正多项历史误判：
  - **`#209`（`0x4af928`）**：推翻旧误判 `assert_failed::<u64|usize, u64|usize>`（旧引错误 macOS `0x5b1b18`，与真目标同为 `28/31` 助记符比），订正为 **`core::panicking::assert_failed::<(usize, usize), (usize, usize)>`**（唯一 GOT `0x9bbfd8`、唯二调用方 `0x4afc10`/`0x4b03c0`、`0x95e0f0 → openh264-0.6.1/src/formats/yuv.rs:122:9`、虚表 `0x95e088` `size=8` 为 `&(usize, usize)` 指针尺寸、`0x43ad70` 为 `<&(usize, usize) as Debug>::fmt`、macOS `x86_64 0x594a45` / `arm64 0x4c9f7c`）。
  - **`#061`（`0x4362f0`）**：推翻单类型 `Node`，订正为闭合 **4 路 ICF** `<Callable>::from_object_method::<Control / Button / Node / LineEdit, &str>`（macOS `0xe9560`、7 处 Linux 信号名调用方）。
  - **`#034`（`0x3ca9b0`）**：推翻 `== write_all` 表述，订正为唯一 **`alloc::vec::Vec::<u8>::extend_from_slice`**（`()` 返回 ABI 无 `xor eax, eax`，证伪 macOS `0x564230` `write_all`；对拍 macOS `0xe24f0` 与 5 调用方 / 9 处 `b"}"` 闭合调用）。
  - **`#216`（`0x4ffdb0`）**：移除错误 `mac 0x5642a0`（实为 `String::to_socket_addrs`），钉定真 macOS `0x195d80`（及孪生 `0x3d0bd0`）与闭合唯一引用方 `0x3e72b0`（加载 `0x4ffdb0` 与 `0x1b4407`）。
  - **`#035..#042`、`#055..#060`、`#012/#013/#115`、`#226`**：`#039`/`#041` 对齐为 `SerializeMap::serialize_entry`；`#035..#038, #040` 补记 ABI 说明（`SerializeStruct::serialize_field` 直接委托 `SerializeMap::serialize_entry`，无符号 Linux 上 ABI 相同，值类型 `T` 均已由 JSON 键字面量与值编码逐一核实）；`#055..#060` 改用各自真实类 macOS 符号取代旧 `TextEdit 0x6a060`；`#012`/`#013`/`#115` 改为直接从地址经虚表链核验；`#226`（`0x514790`）唯一引用方 `owner_or_caller` 订正为 `0x515590[graphwar_backend]`（紧邻格式串 `0x1ad54b` `"src/graphwar_backend.rs:142"`）；保留 `#227 0x518a10`（`graphwar_mode_manager::TimeMode` `#[derive(Serialize)]`）、`#050 0x3e8a60`（`GraphwarEvent::clone`）与 `#051 0x3e90f0`（`<String as FromIterator<char>>::from_iter::<Take<Skip<Chars>>>`）订正。

〔观测〕合入后 `re/fixtures/global_triage.tsv`（`13,263` 行）全量重算结果为：`implemented = 555`（4.18%）、`real-missing = 0`（0.00%）、`na:std-mono = 1,808`（13.63%）、`na:gdext-glue = 1,461`（11.02%）、`na:other = 6,546`（49.36%）、`unknown = 2,893`（21.81%）。`re/tools/check_evidence_ledgers.py` 已接入六表逐行双向校验，强制满足三表精确划分 `triage_248_audit 非游戏 (245) == real_missing (0) ∪ 既有 L6 库与编译器入口 (51) ∪ L6-audit194-g1..g6 (194)`。复跑下列命令：

```bash
P=.reference/venv/bin/python
for s in audit194_g1_typeid audit194_g2_mgrdrop audit194_g3_fdesplit audit194_g4_dropmutex audit194_g5_hashbrown audit194_g6_libs
do
    "$P" "re/tools/$s.py" --check
done
"$P" re/tools/test_audit194_negative.py
"$P" re/tools/global_triage.py --control
"$P" re/tools/global_triage.py --denom-outside --check-ledger
"$P" re/tools/check_evidence_ledgers.py --check
"$P" -m unittest discover -s re/tools -p test_check_evidence_ledgers.py -v
python3 re/tools/check_status.py
```

## 227. 385 条未知起点的跨台账与边界实证审计（Task B / Task C）

〔逐位/观测〕在 §226 完成 `real-missing = 0` 清底后，本轮进一步对 `re/fixtures/global_triage.tsv` 此前 `2,893` 条 `unknown`（`2,866 no-evidence + 27 str-weak-game`）中的 **385 条**高价值目标完成逐地址二进制取证与独立对抗复核，按互不重叠的 5 张台账接入 `re/tools/global_triage.py`（`L6-unknown-b-{core,std,weak}` `121` 条 + `L6-unknown-c-{mid,edge}` `264` 条 = `385` 条，与 194 条 `L6-audit194-*` 及历史 248 条 `triage_248_audit.tsv` 均 `0` 重叠），另附只读 C5 预审台账 `re/fixtures/c5_missing_fde_preaudit.tsv`。本轮严守红线：不改动 `src/*.rs`、`re/fixtures/triage_248_audit.tsv`、`re/fixtures/global_triage_entries.tsv`（132 行）、冻结分母（`13,263` `.text` 起点与 `527` `function_coverage.tsv`）及 `global_triage.py` 启发式规则（`VOL_CAP` / `struct_na` / `GAME_STRONG`）。

| 组层 | 条数 | 证据档位 | `cls / sub` 分布 | 台账与可复跑校验器 |
|---|---|---|---|---|
| `L6-unknown-b-core` | 39 | 7 `逐位` + 32 `观测` | `na:gdext-glue/godot-core` 16、`na:other/spec:serde-json` 4、`na:other/vtable-shim` 4、`na:other/third-party` 3、`implemented/closure:recovered` 3、`na:other/macro-derive` 2、`na:std-mono/spec-std` 2、`na:std-mono/{spec-drop,spec-fmt,spec-rc,spec-io,spec-hash}` 各 1 | [unknown_b_core.tsv](../fixtures/unknown_b_core.tsv) / [unknown_b_core.py](../tools/unknown_b_core.py) |
| `L6-unknown-b-std` | 66 | 66 `观测` | `na:std-mono` 53（`spec-hash` 21、`spec-rc` 15、`spec-std` 10、`spec-sort` 3、`spec-fmt` 2、`spec-tls` 2）、`na:other` 11（`drop-glue` 9、`macro-derive` 2）、`na:gdext-glue/godot-core` 2 | [unknown_b_std.tsv](../fixtures/unknown_b_std.tsv) / [unknown_b_std.py](../tools/unknown_b_std.py) |
| `L6-unknown-b-weak` | 16 | 16 `观测` | `na:other/third-party` 6、`na:std-mono/{spec-fmt,spec-io,spec-hash}` 各 3、`na:gdext-glue/godot-core` 1 | [unknown_b_weak.tsv](../fixtures/unknown_b_weak.tsv) / [unknown_b_weak.py](../tools/unknown_b_weak.py) |
| `L6-unknown-c-mid` | 167 | 167 `观测` | `na:other/dup:ghidra-split` 167（`attributed = fragment`） | [unknown_c_mid.tsv](../fixtures/unknown_c_mid.tsv) / [unknown_c_mid.py](../tools/unknown_c_mid.py) |
| `L6-unknown-c-edge` | 97 | 97 `观测` | `na:other/dup:ghidra-split` 84（`attributed = fragment`）、`na:other/third-party` 9、`na:std-mono/spec-std` 2、`na:other/crt-runtime` 2 | [unknown_c_edge.tsv](../fixtures/unknown_c_edge.tsv) / [unknown_c_edge.py](../tools/unknown_c_edge.py) |
| **合计（去重）** | **385** | **7 `逐位` + 378 `观测`** | **`implemented` +3、`na:std-mono` +71、`na:gdext-glue` +19、`na:other` +292、`unknown` −385** | `check_evidence_ledgers.py --check` 双向校验 |

### 227.1 Task B：121 条跨台账与弱信号 `unknown` 审计

- **核心组 `L6-unknown-b-core`（39 条，0 未决，0 新增未实现独立游戏业务方法）**：按类别含 `18 generic-monomorphization`、`11 compiler-wrapper`、`3 recovered-method-closure`、`3 macro-derive`、`4 std-or-third-party`（内部类型状态：`30 unique + 4 closed-icf + 5 n/a`）。关键核证项：
  - **`0x43ad70`（`na:std-mono / spec-fmt`，`观测`）**：实证为 `<&(usize, usize) as core::fmt::Debug>::fmt`；虚表 `0x95e088` 处 `size = 8` 为引用字长而非底层 16 B 元组尺寸，避免误判为 8 B 业务对象。
  - **`0x537c80`（`na:std-mono / spec-io`，`观测`）**：5 B 尾跳至 `0x58e370`（`std/src/io/mod.rs:2240:53 default_read_until`），经虚表宿主链定型为 `<std::io::Cursor<alloc::vec::Vec<u8>> as std::io::BufRead>::read_until`，补充 [C-08](CONFLICTS.md) 宿主证据而不提前关闭其余两项未定型第三方条目（`0x52da20` / `0x52fb80`）。
  - **3 条恢复线程闭包（`implemented / closure:recovered`，`attributed = closure`，`观测`）**：均经 `std::sys::backtrace::__rust_begin_short_backtrace` 经唯一 GOT 槽与 `spawn_unchecked` 适配层钉回父方法且已核实存在于复原源码 `src/`，无新增源码缺口：
    - `0x438220`（GOT `0x9bb918 ← 0x43ae20` ← `0x4c5fa0`）：`GraphwarCrashReporter::send_pending_report::{closure#0}`（`src/graphwar_crash_reporter.rs`）；
    - `0x438780`（GOT `0x9bb930 ← 0x43b3b0` ← `0x479520`）：`GraphwarComputerPlayerManager::handle_turn_info_event::{closure#2}`（`src/graphwar_computer_player_manager.rs:276`）；
    - `0x438830`（GOT `0x9bb938 ← 0x43b5b0` ← `0x44f990`）：`GraphwarGameServer::start::{closure#0}`（`src/graphwar_game_server.rs:130`）。
- **标准库/容器单态化组 `L6-unknown-b-std`（66 条，`观测`）**：`51 generic-monomorphization + 9 std-or-third-party + 4 compiler-wrapper + 2 macro-derive`；内部类型确定度为 `55 unique + 6 closed-icf + 2 partial + 3 n/a`（3 条 `n/a` 为 `__rustc::__rust_{alloc,realloc,no_alloc_shim_is_unstable_v2}`）。其中 **2 条诚实保留 `inner_certainty = partial`**（类/子类已确认，但无符号 Linux 下泛型内部实参未完全唯一闭合）：`0x43d1c0`（`Arc<Mutex<T>>::drop_slow`，`T ∈ {ConnectionState, bool, <=8B no-drop}`）与 `0x460c20`（5 槽 `RawVec<T>::grow_one` ICF）。
- **弱游戏词组 `L6-unknown-b-weak`（16 条，`观测`）**：针对 `global_triage.py` 用 `cstr(160)` 跨串读取命中的 `str-weak-game` 逐条校验精确 `(ptr, len)` 切片，证实全部 16/16 为非游戏代码（`5 rodata-bleed-str + 3 rodata-bleed-io-msg + 4 rodata-bleed-simd + 4 literal-3p-cstring`）。连同归入 `b-core` 的 10 条与归入 `c-edge` 的 1 条，全表原有 **27 条 `str-weak-game` 全部清零**。
- **跨组重叠裁定**：原 122 条跨台账候选与 Task C 的唯一交集地址 **`0x50908d`** 归属 `L6-unknown-c-edge`（`unknown_c_edge.tsv`），实证为父 FDE `0x508fb0..0x50908f` 内指令中段切分（`dup:ghidra-split`），故 B 实际登记 121 条、C 登记 264 条，去重合计 **385** 条。

### 227.2 Task C：264 条边界/切段/无 FDE 审计、C4 溯源与 C5 只读预审

- **纯指令中段组 `L6-unknown-c-mid`（167 条，`观测`）**：对 138 个父 FDE 实施无空洞线性反汇编、`.eh_frame_hdr` 校验、LSDA 着陆点解析与全 ELF 5 类外部引用扫描（重定位、非可执行 8 B 指针、分支、RIP 相对、立即数），确认 167/167 均落于合法指令中段、`ext_ref_count = 0`、`lsda_lpad_match = false`，统一归为 `na:other / dup:ghidra-split`（`attributed = fragment`）。
- **混合边界与无 FDE 组 `L6-unknown-c-edge`（97 条，`观测`）**：
  - **51 条指令中段切分**（含跨组交集 `0x50908d` 与 `0x4d90df`；与 `c-mid` 167 条合计 **218** 条指令中段）+ **33 条父 FDE 内合法指令边界切分**（`19 internal-branch + 8 fallthrough + 3 jump-table-arm + 2 align-nop + 1 lsda-lpad`），合共 `84` 条（与 `c-mid` 合计 **251** 条）归 `na:other / dup:ghidra-split`（`attributed = fragment`）。
  - **4 条 `ring-0.17.8` 多入口手写汇编**（指令边界独立次级入口：`0x64d4f0` `_aesni_encrypt6`、`0x64d5fa` `_aesni_encrypt8`、`0x64e921` `_vpaes_schedule_low_round`、`0x65ea14` `chacha20_poly1305_open` 共享尾跳），归 `na:other / third-party`。
  - **9 条无 `.eh_frame` 覆盖的独立汇编/运行时入口**：5 条 `ring-0.17.8` AES 密钥扩展叶例程（`0x64e360`/`0x64e367`/`0x64e3e0`/`0x64e3e7`/`0x64e400` → `na:other / third-party`）、2 条 `libunwind` 汇编（`0x94ea98` `__libunwind_Registers_x86_64_jumpto` 与 `0x94eaf8` `__unw_getcontext` → `na:std-mono / spec-std`）、2 条 `glibc` `libc_nonshared.a` 包装（`0x94eb50` `stat64` 与 `0x94eb70` `fstat64` → `na:other / crt-runtime`）。复算 `global_triage.py:build_index()` 的 `bisect_right` 归属证实 `0x94eb70` 上报的 **`1,571` 调用方为表尾钳位伪影**（`1,526 .plt + 39 __lcxx_override + 6 未映射中段 = 1,571`），实际 `0x94eb70` 零直接调用、仅通过唯一 GOT 槽 `0x9bf6e8` 被 `std::sys::pal::unix::fs` 调用 3 次（`0x905196`/`0x9074f9`/`0x90b24d`）。
- **C4 父 FDE 身份溯源**：251 条 `dup:ghidra-split` 归属 **164 个**去重父 FDE（`c-mid` 138 + `c-edge` 26，零交集），其中 22 个父 FDE 已有独立符号或 `panic::Location` 证据、**142 个**父 FDE 仍诚实标记 `parent_identity_unknown = true`（对应 `c-mid` 158 行 + `c-edge` 46 行），不因切段排除而倒推父函数业务身份。
- **C5 只读预审（[c5_missing_fde_preaudit.tsv](../fixtures/c5_missing_fde_preaudit.tsv)）**：Linux `.eh_frame` 13,426 个 `.text` FDE 中有 **1,545 个**未进入 Ghidra `13,263` 起点集；按与既有游戏函数直接/槽位相连筛出 **183 个** FDE 形成只读预审台账（`0` 个含 `src/` `panic::Location`：`182 none + 1 std`；分布为 `57 weak_caller_vtable_shim`、`42 dealloc_drop_glue`、`37 tiny_vtable_stub_le_32B`、`36 other_game_connected`、`10 serde_deserialize_helper`、`1 std_io_mono`），保持冻结 `13,263` 分母不变。

〔观测〕合入后 `re/fixtures/global_triage.tsv`（`13,263` 行）全量重算结果为：`implemented = 558`（4.21%，含 `426 F1 + 127 entry:no-loc + 2 entry:split-loc + 3 closure:recovered`）、`real-missing = 0`（0.00%）、`na:std-mono = 1,879`（14.17%）、`na:gdext-glue = 1,480`（11.16%）、`na:other = 6,838`（51.56%）、`unknown = 2,508`（18.91%，全部为 `no-evidence`，`str-weak-game = 0`）。`re/tools/check_evidence_ledgers.py` 已接入全部 5 张 Task B/C 台账的逐行双向校验与负测试；`audit194_g2_mgrdrop.py`、`unknown_c_mid.py` 与 `unknown_c_edge.py` 均已屏蔽 `L6-unknown-*` 自读循环。复跑下列命令：

```bash
P=.reference/venv/bin/python
for s in unknown_b_core unknown_b_std unknown_b_weak unknown_c_mid unknown_c_edge
do
    "$P" "re/tools/$s.py" --check
done
"$P" re/tools/global_triage.py --control
"$P" re/tools/global_triage.py --self-check
"$P" re/tools/global_triage.py --check-entries
"$P" re/tools/global_triage.py --denom-outside --check-ledger
"$P" re/tools/check_evidence_ledgers.py --check
"$P" -m unittest discover -s re/tools -p test_check_evidence_ledgers.py -v
python3 re/tools/check_status.py
```

## 228. Campaign v2 全库审计、调用图修复与 C-08 收口

〔逐位/观测〕在 [§226](#226-194-条启发式候选的六组逐地址实证清底) 与 [§227](#227-385-条未知起点的跨台账与边界实证审计task-b--task-c) 之后，Campaign v2 对全库工具链、剩余 `unknown`、分母外 `.text` FDE 与历史悬案 C-08 开展了四阶段系统审计（A1–A4、B1–B4、C1–C8、D1–D4、E1–E3、F、G1–G6、H）并经 R1–R4 独立对抗复核，所有校验器均通过 `python -O` 无断言检查：

1. **工具链加固与调用图归属修复（A1–A4）**：
   - **A1 / A2 / A4**：在 [check_status.py](../tools/check_status.py)、[test_denom_owners.py](../tools/test_denom_owners.py)、[check_evidence_ledgers.py](../tools/check_evidence_ledgers.py) 与 [test_check_evidence_ledgers.py](../tools/test_check_evidence_ledgers.py) 中落实逐地址桶绑定、Layer-1/Layer-2 符号真名强校验、非循环自证与 `-O` 安全（零 `ast.Assert`）。
   - **A3**：修复 [global_triage.py](../tools/global_triage.py) 早期 `bisect_right(starts, tgt) - 1` 将 `.plt`、`__lcxx_override`、函数间隙、缺漏 FDE 与指令错位调用错误归并到前驱 Ghidra 起点的问题，升级至 cache v3（精确 `.eh_frame` / no-FDE 代码单元划分），新增 `caller_fns`、`indirect_callers`、`indirect_caller_fns` 与保留追溯列 `callers_legacy`（不参与分类）。修复后原 `L4-prop` 新浮现 3 条 `real-missing/prop:game`：`0x497270` 与 `0x508910` 在 D1/D2 中实证归为标准库/第三方特化，`0x43c3c0` 诚实保留为 `real-missing/prop:game`（`L4-prop`）。

2. **八组在分母实证定型层（`L6-v2-*`，共 `970` 条入表；严格隔离 `preclass` 与 `unknown`）**：

| 层 / 批次 | 台账与校验器 | 总行 | 入表 `L6-v2-*` | 未入表（`preclass` / `unknown` / 既有 `L6`） | 核心结论（证据等级） |
|---|---|---:|---:|---:|---|
| `L6-v2-task-b`（B1–B4） | [v2_task_b_review.tsv](../fixtures/v2_task_b_review.tsv) / `v2_task_b_review.py` | 8 | **8** | 0（覆盖原 `L6-unknown-b-*` 6 址） | 〔观测〕闭合 B1（`0x43d1c0` 3-type `Arc<T>::drop_slow`）与 B2（`0x460c20` 6-type `RawVec::grow_one`）；**正式关闭 C-08（202/202）**（`0x52da20` `hyper`、`0x52fb80` `tokio::sync::oneshot`、`0x537c80` `Cursor<Vec<u8>>::read_until`）；B4 将 `0x438780`/`0x438830` 改判为 `na:std-mono/spec-std`（消除与父方法双计），保留 `0x438220` 为 `implemented/closure:recovered` 并标记 2 处源码缺口。 |
| `L6-v2-c23`（C2/C3） | [v2_task_c23_parents.tsv](../fixtures/v2_task_c23_parents.tsv) / `v2_task_c23_parents.py` | 136 | **110** | 7 已在 `L6-unknown-b-std` 一致；19 分母外不入表 | 〔观测〕264 条 `unknown_c` 切段对应的 136 个宿主父 FDE 全部定型（`na:std-mono 46 / na:other 87 / na:gdext-glue 3`，0 条漏检游戏函数）。 |
| `L6-v2-d12`（D1/D2） | [v2_task_d12_calls.tsv](../fixtures/v2_task_d12_calls.tsv) / `v2_task_d12_calls.py` | 95 | **95** | 0 | 〔逐位/观测〕游戏直调未知 FDE 全量定型；发现 1 条独立未建方法边界 **`0x4eb2c0`**（`EffectDrawer::clear_state`，`real-missing/entry:no-loc`，`逐位`）；解决 A3 浮现的 `0x497270`（`RawTable`）与 `0x508910`（`flate2::GzEncoder`）。 |
| `L6-v2-d34`（D3/D4） | [v2_task_d34_calls_lea.tsv](../fixtures/v2_task_d34_calls_lea.tsv) / `v2_task_d34_calls_lea.py` | 40 | **40** | 0 | 〔逐位/观测〕GOT/LEA 游戏关联未知 FDE 全量定型；发现 1 条 Linux 专用信号处理器 **`0x4b9490`**（`backtracer::signal_handler`，`real-missing/backtracer`，`观测`）。 |
| `L6-v2-e13`（E1/E3） | [v2_task_e13_short.tsv](../fixtures/v2_task_e13_short.tsv) / `v2_task_e13_short.py` | 286 | **280** | 6 `verdict=unknown` 保持 `unknown` | 〔逐位/观测〕≤32 B 短函数（E1/E3）实证定型 280 条（`openh264`、`libc++abi`、`godot-core`、`tiny_http`、`std` 等），0 条游戏逻辑。 |
| `L6-v2-e2`（E2） | [v2_task_e2_short.tsv](../fixtures/v2_task_e2_short.tsv) / `v2_task_e2_short.py` | 273 | **265** | 8 `verdict=unknown` 保持 `unknown` | 〔观测〕≤32 B 短函数（E2）实证定型 265 条（`third-party`、`Any::type_id`、`fmt`、`godot-core`、`classdb:register`），0 条游戏逻辑。 |
| `L6-v2-g13`（G1–G3） | [v2_task_g13_preclass.tsv](../fixtures/v2_task_g13_preclass.tsv) / `v2_task_g13_preclass.py` | 1,049 | **106** | 943 `verdict=preclass` 严禁入表 | 〔观测/推断〕>32 B 中小函数仅将 106 条独立实证 `verdict=resolved` 接入 `L6-v2-g13`；其余 943 条 `preclass`（`推断`）仅保留在独立台账供后续批次使用，0 条游戏函数。 |
| `L6-v2-g46`（G4–G6） | [v2_task_g46_preclass.tsv](../fixtures/v2_task_g46_preclass.tsv) / `v2_task_g46_preclass.py` | 684 | **66** | 618 `verdict=preclass` 严禁入表 | 〔观测/推断〕>32 B 大函数仅将 66 条独立实证 `verdict=resolved`（45 `ring_crypto_asm` + 19 `String::write_char` + 2 `thread::Builder::spawn_unchecked_`）接入 `L6-v2-g46`；618 条 `preclass` 严禁入表，0 条游戏函数。 |

3. **五组冻结分母外 `.text` FDE 独立台账（原始记录 `1,557` 条、去重唯一 `1,545` 个 [= 全量缺失 `.text` FDE `13,426 - 11,881`]，跨表重叠 `12` 个均落在 `F ∩ H` [0 语义冲突；其中 5 条在 H 侧仍留弱预分类 `preclass/推断`、以 F 侧 `resolved/观测` 为准]，最终去重有效裁决 `223` `resolved` + `1,322` `preclass` = `1,545`，详见 [v3_task_a2_offdenom_overlap.tsv](../fixtures/v3_task_a2_offdenom_overlap.tsv)；与 13,263 Ghidra 起点严格零重叠，绝不混入 `global_triage.tsv`）**：
   - `v2_task_c1_intersect.tsv`（**6** 条：C1 交集 FDE，全 `resolved`：`4 na:other + 2 na:std-mono`，0 漏检游戏行为）；
   - `v2_task_c23_parents.tsv` 分母外子集（**19** 条：`in_ghidra_13263=false` 父 FDE，全 `resolved`）；
   - `v2_task_c48_offdenom.tsv`（**177** 条：C4–C8 独立分母外 FDE，0 新独立游戏助手 [`is_new_game_helper=false` 177/177]，但暴露 **1 处真实源码缺口**：`0x3b7dd0` 内联 `GraphwarBackend::drop` 缺口，见下方第 4 项）；
   - `v2_task_f_c5missed.tsv`（**21** 条：补扫修复原 C5 扫描器遗漏的 RIP-LEA 与 vtable 槽引用 FDE，含 20 条 `std::fmt`/库代码 + 1 条已实现游戏闭包 `0x3dcb90` [`GraphwarPlayScreenControl::new::{closure#2}` 2-way ICF]，0 源码缺口）；
   - `v2_task_h_missing_fdes.tsv`（**1,334** 条：`H_rest` 剩余分母外 FDE，7 `resolved` + 1,327 `preclass`，0 漏检游戏行为）。

4. **新暴露的 5 处真实 `src/*.rs` 缺口与台账勘误（保留诚实记录，不越界修改 `src/`）**：
   - **`0x4eb2c0`（`EffectDrawer::clear_state`，`逐位`，D1/D2）**：Linux 2.0.60 独立 388 B 方法，由 `GraphwarPlane::clear_state`（`0x4bdf71`）调用；v2 时 `src/graphwar_plane.rs:706` 内联重建 `runtime.groups`，`src/effect_drawer.rs` 尚缺独立 `EffectDrawer::clear_state(&mut self)` 方法边界，且 `re/fixtures/cross_platform_helpers.tsv:36` 将其误标为 `historical-standalone`（后续修正见 §232）。
   - **`0x4b9490`（`backtracer::signal_handler`，`观测`，D3/D4）**：Linux 专用 `extern "C" fn(c_int)`，由 `GraphwarRootNode::ready`（`0x3a2e2b`）通过 `libc::signal` 注册至 `SIGUSR1`（10）与 `SIGUSR2`（12）。v2 交付时缺少这一入口，后续接线和时序差异见 [§235](#235-linux-诊断信号与回溯)。
   - **`0x438220`（`GraphwarCrashReporter::send_pending_report::{closure#0}`，`观测`，B4）**：v3 交付时 `src/graphwar_crash_reporter.rs` 仅接入测试宿主，生产启动路径见[§236](#236-崩溃报告的启动与发送)。
   - **`0x438830`（`GraphwarGameServer::start::{closure#0}`，`观测`，B4）**：地址本身为 `std::sys::backtrace::__rust_begin_short_backtrace` 跳板（已改判 `na:std-mono/spec-std` 避免与 `GraphwarGameServer::start` 双计），但比对暴露 `src/graphwar_game_server.rs` 线程启动闭包存在行为细节差异待后续对齐。
   - **`0x3b7dd0`（`core::ptr::drop_in_place<RcInner<RefCell<GraphwarBackend>>>` 内联 `GraphwarBackend::drop`，`观测`，C4–C8 分母外；同见在分母 `L6-media` `0x525f60` `Rc::drop_slow`）**：本身属于编译器 drop glue（`is_new_game_helper=false`），但内联了原版 `<GraphwarBackend as Drop>::drop`：`0x3b7de9` 判 `client` 非空后经 GOT `0x9ba958` 调 `0x516370`（`GraphwarGameClient::disconnect`），`0x3b7e00` 判 `server` 非空（niche `!= 4`）后直调 `0x44f750`（`GraphwarGameServer::stop`），随后按声明序析构 9 字段（`function_text → room_name → server → client → replay → lan_broadcaster → broker → player_config → subscriptions`），LSDA `0x96540` 令 `disconnect`/`stop` 异常均落 `0x3b7ff6` 清理全部 9 字段并 `_Unwind_Resume`（`0x94b340`），清理期二次 panic 走 `0x9254ab` 中止；Android 2.0.60（`0x3ad7f4`）、macOS x86_64（`0x117a00`/`0x83740`）、macOS arm64（`0x15bc88`/`0x345c8`）与 Windows x64 2.0.60（RVA `0x1da1a0`/`0x141f10` → `0x1305b0`/`0x170070`）五端一致。v2 复核时仅开发构建有清理诊断表的 `Drop`，双配置均遗漏这两次调用。修复与复跑见 §231。

5. **收官后的 `global_triage.tsv`（冻结分母 `13,263` / `527` 均不变）**：
   - `implemented = 556`（`426 F1 + 127 entry:no-loc + 2 entry:split-loc + 1 closure:recovered`）
   - `real-missing = 3`（历史 `triage_248_audit.tsv` 待查 `0`；非 248 实缺/候选 `3`：`0x43c3c0` `L4-prop`、`0x4eb2c0` `L6-v2-d12`、`0x4b9490` `L6-v2-d34`）
   - `na:std-mono = 2,144`、`na:gdext-glue = 1,568`、`na:other = 7,253`、`unknown = 1,739`（较前轮 `2,508` / A3 后 `2,668` 净收敛 `769` / `929` 条；剩余 1,739 条仍保持诚实 `unknown`，无任何 `preclass` 混入）。

```bash
P=.reference/venv/bin/python
for s in v2_task_b_review v2_task_c1_intersect v2_task_c23_parents v2_task_c48_offdenom \
         v2_task_d12_calls v2_task_d34_calls_lea v2_task_e13_short v2_task_e2_short \
         v2_task_f_c5missed v2_task_g13_preclass v2_task_g46_preclass v2_task_h_missing_fdes
do
    "$P" -O "re/tools/$s.py" --check
done
"$P" -O re/tools/global_triage.py --control
"$P" -O re/tools/global_triage.py --self-check
"$P" -O re/tools/global_triage.py --check-entries
"$P" -O re/tools/global_triage.py --denom-outside --check-ledger
"$P" -O re/tools/check_evidence_ledgers.py --check
PYTHONPATH=re/tools "$P" -O -m unittest test_denom_owners test_global_triage test_check_evidence_ledgers test_audit194_negative test_hashmap_order_scene
python3 -O re/tools/check_status.py
```

## 229. Campaign v3 验收加固、源码缺口蓝图与剩余未知全量审计

〔逐位/观测〕在 [§228](#228-campaign-v2-全库审计调用图修复与-c-08-收口) 基线（`3b9e203c`：`unknown = 1,739`、`real-missing = 3`、`L6-v2-* = 970`）之上，Campaign v3 完成 Task A–G 共 21 个并行工作流并全部通过跨模型独立对抗复审（R1a/R1b、R2、R3、R4、R5）与 `python -O` 零 `ast.Assert` 校验。本轮严守边界：零改动 `src/`、`client/`、冻结分母（`13,263` / `527`）、历史 `triage_248_audit.tsv` 与 12 份冻结 `v2_task_*.{tsv,py}` 验证器。

### 229.1 Task A & B：v2 验收加固、34 条勘误、`0x43c3c0` 结案与 5 处源码缺口蓝图

- **A1/A2/A4**：[check_evidence_ledgers.py](../tools/check_evidence_ledgers.py) 与 [check_evidence_ledgers_v3.py](../tools/check_evidence_ledgers_v3.py) 新增全表 `src_gap` 防漏闸、有界 `--check-docs` 同步与全局跨表 `seen_off` 修复，证实 v2 分母外原始 `1,557` 行 = 去重唯一 **`1,545`** 个缺失 `.text` FDE（`F ∩ H` 12 条重叠 0 冲突、5 条 H 弱 `preclass` 由 F 升格，去重有效 `223 resolved + 1,322 preclass`，见 [v3_task_a2_offdenom_overlap.tsv](../fixtures/v3_task_a2_offdenom_overlap.tsv)），并补证 Windows 2.0.60 PE `0x1da1a0`/`0x141f10` 令 `0x3b7dd0` 五端全达 `观测`。可复用扫描器 [v3_cross_ledger_scan.py](../tools/v3_cross_ledger_scan.py) 在基线检出 155 条 `candidate-only`（含阳性对照 `0x43c3c0`）；合入 `L6-v3-*` 后 137 条已传播，[v3_task_a4_unpropagated.tsv](../fixtures/v3_task_a4_unpropagated.tsv) 在 v3 交付时余 18 条 `candidate-only`。现行空表及阳性对照见[§237](#237-未定入口与区域推断的复核)。
- **A3（970 条反向审计与 `L6-v3-a3-errata`）**：[v3_task_a3_970_audit.tsv](../fixtures/v3_task_a3_970_audit.tsv) / [v3_task_a_audit.py](../tools/v3_task_a_audit.py) 检出 106 项缺陷（`34` critical `defect_wrong_symbol`、`10` `defect_overclaim_icf_or_vtable`、`15` `defect_formatting_or_sub`、`47` `defect_certainty_label`，并修复 `CONFLICTS.md:18` `0x52da20` 漂移）。保留冻结 v2 台账不变，由 [global_triage_v3.py](../tools/global_triage_v3.py) 通过 **`L6-v3-a3-errata`（34 条）**直接纠正全部 34 条二进制证伪项：`.dynsym #134` `0x4dc6d0`（`__cxa_thread_atexit_impl`）、颠倒回调 `0x436010`/`0x436020`、`0x537da0` `Cursor::read_line`、14 条 ZST `std::io::Empty`、2 条 `Cursor::is_read_vectored`、`0x9302a0` `libm::sqrtf`、`0x930b20`/`0x9492c0` `libc++abi`、`0x94b530`/`0x94b540` `libunwind::_Unwind_{SetGR,GetIP}`、3 条 `UnwindCursor` 虚表串读（`0x94bb60`/`0x94be40`/`0x94be50`）与 6 条 `reqwest/src/connect.rs` 虚表项。
- **B1（`0x43c3c0` → `L6-v3-b1`，`real-missing: 3 → 2`）**：[v3_task_b1_43c3c0.tsv](../fixtures/v3_task_b1_43c3c0.tsv) / `v3_task_b1_43c3c0.py` 实证 `0x43c3c0`（175 B / 55 指令）为 `drop_in_place<std::io::error::Error>`（`na:other/drop-glue`，与 `0x45f160`/`0x4da5d0` `160/175 B` 同体、14/14 Linux 引用、0 游戏 ICF），启发式 `real-missing` 清零。
- **B2–B6 源码修复蓝图**：[v3_gap_b2_effect_drawer.tsv](../fixtures/v3_gap_b2_effect_drawer.tsv)（`0x4eb2c0`，证实 `cross_platform_helpers.tsv:36` 为全表唯一误标）、[v3_gap_b3_signal_handler.tsv](../fixtures/v3_gap_b3_signal_handler.tsv)（`0x4b9490` Linux-only `SIGUSR1`/`SIGUSR2`）、[v3_gap_b4_crash_reporter.tsv](../fixtures/v3_gap_b4_crash_reporter.tsv)（`0x438220` 的启动条件及五份原件中的 `rustls` 字符串，单凭字符串无法确定目录查询实际使用的 TLS 后端）、[v3_gap_b5_game_server.tsv](../fixtures/v3_gap_b5_game_server.tsv)（`0x438830`/`0x4500c0`，新发现 `B5-04..B5-06` 三处差异含 `start` 遗漏清零 `cached_port`）与 [v3_gap_b6_backend_drop.tsv](../fixtures/v3_gap_b6_backend_drop.tsv)（`0x3b7dd0` 五端 `Drop` 与 LSDA 路径，0 `Drop` 于 client/server）。

### 229.2 Task C / D / E / F：1,739 条 `unknown` 与分母外 `H_rest` 审计（0 新增漏检游戏方法）

| 层 / 工作组 | 台账（`-O` 校验器同名 `.py`） | 目标 | 入表 `L6-v3-*` | 余量 / 分母外 | 核心实证结论（证据等级） |
|---|---|---:|---:|---:|---|
| `L6-v3-b1` / `a3-errata` | [v3_task_b1_43c3c0.tsv](../fixtures/v3_task_b1_43c3c0.tsv) / [v3_task_a3_970_audit.tsv](../fixtures/v3_task_a3_970_audit.tsv) | 35 | **35** | 0（取代 34 `L6-v2`） | 〔观测〕`0x43c3c0` 结案 + 34 条 v2 关键误标二进制勘误。 |
| `L6-v3-c134` / `c2` / `d` | [v3_task_c134_splits_sort_gu.tsv](../fixtures/v3_task_c134_splits_sort_gu.tsv) / [v3_task_c2_reexposed.tsv](../fixtures/v3_task_c2_reexposed.tsv) / [v3_task_d_short14.tsv](../fixtures/v3_task_d_short14.tsv) | 204 | **204** | 0 | 〔观测〕C1 27 条 `dup:ghidra-split`；C3 `0x45e5d0` `reqwest::Response` drop；C4 13 `G-U` 纠正 4/13 `L4-prop` 误判；C2 149 条纠正 48/149 `L4-prop` 误判；D 14 条短函数全解。 |
| `L6-v3-e-{openh264,cppabi,ruststd,gdext}` | `v3_task_e_{openh264,cppabi,ruststd,gdext}.tsv` | 1,106 | **1,106** | 0 | 〔逐位/观测〕OpenH264 439（推翻 8）、C++ABI/Unwind 261（推翻 128；2 `libm` Unicorn `逐位`）、Rust std 336（推翻 81；0 游戏 `Drop`）、GDExt 70（推翻 25）。 |
| `L6-v3-e-{net,ring,clap,other}` | `v3_task_e_{net,ring,clap_regex,other}.tsv` | 442 | **321** | **121 `unknown`** | 〔观测/推断/未知〕Net 89 入表 + **118 诚实保留 `unknown`**；Ring 73 全解；Clap/Regex 123 入表 + **3 `unknown`**；Other 36（4 条原 `unattributed` 全解）。 |
| 分母外 **F1 / F2** | [v3_task_f1_hrest_2hop.tsv](../fixtures/v3_task_f1_hrest_2hop.tsv) / [v3_task_f2_hrest_rest.tsv](../fixtures/v3_task_f2_hrest_rest.tsv) | 1,322 | — | 1,322 分母外 | 〔观测/推断〕F1 90/90 `resolved`（2 内联音频 `Drop` 已对齐源码，21 `Manager` 0 `Drop`）；F2 `358 resolved + 874 preclass`，0 `src_gap`，`F1∪F2∪(F∩H) == H_rest(1,334)`。 |

### 229.3 Task G 与收官台账（`13,263` / `527` 分母不变）

- **G1–G3**：[v3_task_g1_holdout.tsv](../fixtures/v3_task_g1_holdout.tsv)（留出 1,524 条，按已给出预测的起点计，单用 L5 判对 18/149（12.08%），单用 L4 判对 71/223（31.84%）。`0x5186c0` 的优先级修正见 §230）；[v3_task_g2_match_bench.tsv](../fixtures/v3_task_g2_match_bench.tsv)（`N=13,007` 单趟 `detail=True` 0% 漂移，`N_rec` Linux↔Win `92.2%` / Linux↔macOS `88.1%`，x86_64↔arm64 `off_J=0.566` / `imm_J=0.360`）；[v3_source_gaps.tsv](../fixtures/v3_source_gaps.tsv) / [v3_source_gap_audit.py](../tools/v3_source_gap_audit.py) 全量扫描 28 张台账，沿 5 正交轴跟踪 11 项。v3 交付时（`b3ac5997`）的快照为（`5 open-src-fix` [`SG-01..SG-05`，含 `na_suppress_guard=true` 保护 `0x3b7dd0` 与 `0x438830`]、`0 open-ledger-fix`、`3 open-platform-limited`、`3 closed` 含 `SG-06` `0x43c3c0`）。当前状态由脚本对照源码复核，保留每条触发记录。
- **v3 交付快照 `b3ac5997`（`0` 级联变化、`0` 新增 `unknown`）**：`implemented = 556`、`real-missing = 2`（`0x4eb2c0`、`0x4b9490`）、`na:std-mono = 2,593`、`na:gdext-glue = 1,630`、`na:other = 8,361`、`unknown = 121`（`E_net 118 + E_clap 3`）；`L6-v2-*` 保留 `936` + `L6-v3-*` 共 **`1,666`**（`1,632` 新增 + `34` `L6-v3-a3-errata`）。

```bash
P=.reference/venv/bin/python
for s in v3_task_a_audit v3_cross_ledger_scan v3_task_b1_43c3c0 v3_gap_b2_effect_drawer \
         v3_gap_b3_signal_handler v3_gap_b4_crash_reporter v3_gap_b5_game_server v3_gap_b6_backend_drop \
         v3_task_c134_splits_sort_gu v3_task_c2_reexposed v3_task_d_short14 \
         v3_task_e_openh264 v3_task_e_cppabi v3_task_e_ruststd v3_task_e_gdext \
         v3_task_e_net v3_task_e_ring v3_task_e_clap_regex v3_task_e_other \
         v3_task_f1_hrest_2hop v3_task_f2_hrest_rest v3_task_g1_callgraph_bias v3_task_g2_disasm_match v3_source_gap_audit
do
    "$P" -O "re/tools/$s.py" --check
done
"$P" -O re/tools/check_evidence_ledgers.py --check --check-docs
"$P" -O re/tools/v3_task_a_audit.py --check --check-docs
PYTHONPATH=re/tools "$P" -O -m unittest test_denom_owners test_global_triage test_check_evidence_ledgers test_v3_source_gap_audit test_audit194_negative test_hashmap_order_scene
python3 -O re/tools/check_status.py
```

## 230. Teamwork 独立审计与合入复核

### 230.1 固定样本与证据边界

〔观测〕Teamwork M6 在 `3b9e203c` 选样。[审计摘录](../fixtures/teamwork_coverage.tsv)保留起点、FDE 范围、原分类、分簇、深度、结论及原交付内相对索引。只导入审计记录，不以审计者给出的类型名替换 [Linux 总表](../fixtures/global_triage.tsv)。[核对工具](../tools/teamwork_review.py)独立解析 Linux 2.0.60 的 `.eh_frame`，可从固定提交重选样本，也可与原交付逐行比对。

| 集合 | v2 选取规则，均限 `na:*` | 起点 | 深查或获外证 | 其中含游戏逻辑 |
|---|---|---:|---:|---:|
| A | 名称含 `graphwarrust` 或子类为 `drop-glue`、`vtable-shim` | 425 | 425 | 16 |
| B | L4 传播，排除 G1–G6 预分类 | 713 | 713 | 0 |
| C | L5 区域投票 | 4,961 | 1,276 | 4 |

〔观测〕6,099 个起点落在 5,305 个 FDE，分 4,244 簇。M6 深查 2,059 条、外证覆盖 355 条，两组合计判非游戏 2,394 条、含已覆盖逻辑 19 条、含缺口 1 条。到 `b3ac5997`，样本的 `cls/sub/layer` 均未变。按 v3 重选时，A 组新增 142 条，原审计没有覆盖。样本之外的被调函数另行记账。

〔未知〕M6 交付时有 3,685 条仅自动筛查。C 组 `region:gdext` 的 337 条中，61 条深查或有外证，4 条含游戏逻辑，当时余下 276 条待核。后续先核 9 条（§234），再核 267 条（§237）。B 组 92 个跨类标记中有 16 个从 `na:other` 标向编译器胶水。后续[逐地址复核](#234-teamwork-跨类标记与相邻入口复核)统计了实际改类数。

〔观测〕留出 414 条归入 225 簇。任一成员高风险则预测阳性，含游戏逻辑即实际阳性，包括已覆盖逻辑。TP 2、FN 1、FP 63、TN 159。只有 3 个实际阳性簇，不能外推全库漏检率。

### 230.2 源码差异与按钮通道

| M6 发现 | Linux 2.0.60 入口 | 与 [v3 差异表](../fixtures/v3_source_gaps.tsv) 的关系 |
|---|---|---|
| `gap_001` | `0x525f60` 与分母外 `0x3b7dd0` | 同一 `SG-01` 后端释放链，已在 §231 复核修正 |
| `gap_002` | `0x3b6e90 → 0x3a5660` | 从 A 组包装器追到已指认为 F1 的回调，本次补回发送失败时的 `unwrap` |
| `gap_003` | `0x438830 → 0x4500c0` | 归入 `SG-05`。合并时只修正了构造顺序，后续补回[绑定与关房顺序](#233-本机服务端重启与关房) |

〔观测〕[按钮通道复跑](../tools/button_channel_oracle.py)从 `ready` 的 `0x3a3584` 执行到 `0x3a3745`，取得普通按钮回调的 `FnMut` 与 `FnOnce` 两个入口。发送点 `0x3a56de → 0x3f3890`。接收端仍在时，首槽内容等于传入命令。先经 `0x403550` 销毁最后一个接收端时，发送失败，经 `0x3a572a → [0x9ba678] → 0x925430` 进入 `unwrap_failed`，位置为 `src/graphwar_root_node.rs:1338:35`。

〔逐位〕两入口均核对 `fire`、中文和空串在原版队列或 `SendError` 内的字节。〔观测〕复原端单独编译实际闭包，对照成功入队和断开后 panic。原版模拟替代分配器与内存复制，止于 panic 入口。未测实际展开、终止或普通网络掉线。功能按钮走另一套回调。

### 230.3 归属勘误

〔观测〕[D1/D2](../fixtures/v2_task_d12_calls.tsv)改正两个同长排序实例和一次迭代器释放的调用者。主函数名不变。以下前两行的四个后继各自共享比较器的 `Location`，按调用链核对，仍属通用库特化。

| 入口 | Linux 调用点与目标 | 对应后继与原版行列 | macOS x86_64 调用点与目标 |
|---|---|---|---|
| `calculate_functions` `0x51b440` | `0x51cb96 → [0x9bbdc0] → 0x4605f0` | `0x481140 / 0x482c20 / 0x41b880 / 0x4600e0`，`169:94` | `0xb516f → 0x8c070` |
| `calculate_functions_old` `0x51d080` | `0x51e53b → [0x9bbdb8] → 0x4604c0` | `0x481870 / 0x4825b0 / 0x41bdf0 / 0x4602f0`，`273:90` | `0xb6a31 → 0x8c1a0` |
| 同上 | `0x51ea7b → 0x3cd180` | `IntoIter<FunctionResult>` 析构 | `0xb6f15 → 0xe8c20` |

〔观测〕通道析构 `0x402820 / 0x403550` 对应的 macOS `0xc3420 / 0xc4f60` 各有 `String` 和 `RxTxData` 两个别名。32 字节是槽距，不能据此称消息长 32 字节。已收窄为 `closed-icf`。[A3](../fixtures/v3_task_a3_970_audit.tsv)标出这五处复核，原 v3 的 34 条错名和 72 条其他标记单独保留。

〔观测〕`0x43c3c0` 沿用 [B1](../fixtures/v3_task_b1_43c3c0.tsv) 的 `std::io::Error` 析构归属。与 `0x45f160 / 0x4da5d0` 各有 160/175 字节相同，相对寻址归一后 55 条指令相同，另有低两位标签与 `0x43d120` 错误分支尾跳。M6 的 `FnOnce` 猜测另见[编译器反例](#2342-判据和反例)。

〔观测〕[区域优先级](../fixtures/v3_task_g1_holdout.tsv)修正后，L5 会保留已判族的 L2/L3，弱字符串未定项仍能补全。旧规则仅在 `0x5186c0` 覆盖了 G2 误判。此项最后仍由 L6 原版证据确认为 `GraphwarModeManager::new`，最终分类没有变化。

```bash
P=.reference/venv/bin/python
"$P" -O re/tools/teamwork_review.py --check --baseline --list-new
# 持有 M6 原交付时可追加 --audit-root "$AUDIT_ROOT"
"$P" -O re/tools/button_channel_oracle.py --check
for s in v2_task_d12_calls v3_task_a_audit v3_task_b1_43c3c0 v3_task_g1_callgraph_bias
do
    "$P" -O "re/tools/$s.py" --check
done
```

## 231. 后端释放时的断开与停服

〔观测〕`SG-01` 与 Teamwork `gap_001` 指向同一份 `GraphwarBackend::drop`。在 Linux 2.0.60，最后一个强引用释放进入 `0x525f60`，初始化展开还可经 `0x3b7dd0` 清理内部值。前者在 13,263 个起点内，后者在分母外。两者都带有内联的游戏逻辑，归属仍按原来的析构入口登记。

| 相对 `RcInner` 的条件 | `0x525f60` 内调用点 | `0x3b7dd0` 内调用点 | 动作 |
|---|---|---|---|
| `+0x1f8` 的客户端存在 | `0x525f86` | `0x3b7df6` | 经 `0x9ba958` 调 `0x516370` 断开 |
| `+0x78` 的服务端标记不等于 4 | `0x525f99` | `0x3b7e09` | 调 `0x44f750` 停服 |
| 两次判断结束 | `0x525f9e` | `0x3b7e0e` | 按 §228 所列顺序清理九个字段 |

〔观测〕[五份发行库的静态核对](../fixtures/v3_gap_b6_backend_drop.tsv)覆盖 11 个入口，包括 Windows x64 的独立函数。若 `disconnect` 抛出异常，异常处理表指向字段清理，跳过普通路径中的 `stop`。手动退出会提前清空客户端和回放槽，直接复用 `stop_client()` 会改变停服时仍存活的对象。复原端两个构建都先借用两个槽完成操作，再让 Rust 按声明顺序释放字段。开发构建还移除诊断表项。九个偏移由编译期断言检查，布局依赖目标和工具链。

〔观测〕[Linux 原机码样本](../fixtures/backend_drop_truth.jsonl)使用构造的所有权头和辅助字段，两个入口各十例。握手后以连接号 92 断开，发出一帧 `ConnectionRemoved`，原因为 `null`。已连通但尚未分配连接号时仅关闭套接字。运行中的服务端收到一条 `stop`。控制通道已关闭时发送失败，仍调用 `join`。手动清空两槽后再释放，没有第二次发送。两次额外负对照保留自动字段清理，只屏蔽显式调用，观察到套接字仍关闭、断开帧消失、线程分离。

〔逐位〕[本机回环回归](../tests/server_lifetime_truth.rs)将直接释放与手动退出两种场景的断开帧完整字节分别对照上表两个入口，另查服务端收到的命令、连接状态及引用存活顺序。战役存档的缺模块测试只保留断开所需的连接模块，仍检验读取状态管理器失败的原异常边界。

〔观测〕本次复核用 Linux x86_64 Rust 1.100.1 编译两套构建，再用本机 Rust 1.99.1、llvm-mingw 和 NDK r27c 交叉链接 Windows x64 及 Android ARM64 的 `player-build`。均通过九个字段的偏移断言，总大小依次为 608、616、608 字节。两份交叉产物均导出 `gdext_rust_init`。交叉构建环境见[构建说明](18-build.md) §4，在相应的 `cargo build` 命令上加 `-p gw2-rebuild --no-default-features --features player-build`。

〔未知〕原机码探针替代了系统网络和线程调度，`join` 只验调用。借用冲突执行至 `0x9252f0` 的异常入口，展开顺序来自静态证据。构造的双槽输入不能说明实机初始化失败时同时持有两槽的频率。其余四份发行库未做动态对拍。

```bash
P=.reference/venv/bin/python
"$P" -O re/tools/backend_drop_oracle.py --check
"$P" -O re/tools/v3_gap_b6_backend_drop.py --check
"$P" -O re/tools/v3_source_gap_audit.py --check
cargo test --offline --test server_lifetime_truth backend_
cargo test --offline --test campaign_control_truth five_original_panic_boundaries
```

## 232. 特效清理与回放倒带

〔观测〕原版 Linux 2.0.60 的 `GraphwarPlane::clear_state` 在更新实体后借用特效绘制器，`0x4bdf71` 调 `0x4eb2c0`，随后清理函数绘制器。旧版 Windows 的具名方法位于 `0x1800ff9d0`。同版 Windows、macOS 的两个架构及 Android 在平面重置中内联这一操作。各端范围与反证见[六份二进制核对](../fixtures/v3_gap_b2_effect_drawer.tsv)。

| Linux 路径 | 活动粒子表 | 待处理 ID |
|---|---|---|
| `EffectDrawer::clear_state`，`0x4eb2c0..0x4eb444` | 释放粒子向量和旧表，换用新建的空表 | 保留 |
| `EffectDrawer::process` 发现客户端缺席，`0x4e34b1..0x4e35c3` | 清掉粒子，保留表的分配和哈希状态 | 保留 |

〔逐位〕在构造输入上执行 Linux 独立入口，核对已初始化的线程局部状态、空表、首次初始化和相邻字段哨兵四条路径。即使原表已空，也会消费新哈希状态。`+0x00..+0x30` 的队列和 Godot 基类以及 `+0x60..+0x70` 的两个缓存引用保持原值。首次初始化的随机数来自探针指定的输入。缺客户端时的分支依照原版控制流和字段写入判定，证据为〔观测〕。

〔观测〕`SG-02` 补回平面调用的独立方法。原来平面内联的赋值已经会换新表，这次修正源码边界并收窄字段可见性。[客户端回放检查](../../client/tools/drawer_subscriptions_check.gd)分别在处理特效前后倒带，核对未处理的 ID、已分配表的容量归零及再次播放时的 80 个粒子。[断开回归](../tests/effect_drawer_truth.rs)直接向处理函数传入空客户端，核对丢弃粒子时容量、待处理 ID 和缓存引用不变。整场退出还会触发平面重置，无法单独检验后一个分支。

保留 [D1/D2 的原始缺口](../fixtures/v2_task_d12_calls.tsv)与 [B2 的 `3b9e203c` 记录](../fixtures/v3_gap_b2_effect_drawer.tsv)。现行 [全局表](../fixtures/global_triage.tsv)仍按 `L6-v2-d12` 指认 `0x4eb2c0`，分类改为 `implemented/entry:no-loc`。与 §231 相比仅此起点的分类变化。复核器检查旧判定、符号、调用点及新实现，拒绝未解释的绑定差异。该条不进入冻结的 527 行。

〔观测〕发行构建中平面直接调用独立方法后，`p1_mid` 两次建房的主线程业务序号 173、382 被旧跟踪器标成初始化。原版两次均在 `0x4eb2f6`，复原端均落在 `EffectDrawer::clear_state`。将这条符号路径与原先内联到 `GraphwarPlane::clear_state` 的路径归入同一清理动作后，用相同原始记录复算，402 项业务事件的摘要与既有夹具一致。下列 `PLAYER_CLIENT` 指已部署 `player-build` 发行库并完成导入的独立客户端目录。

```bash
P=.reference/venv/bin/python
"$P" -O re/tools/v3_gap_b2_effect_drawer.py --check
"$P" -O re/tools/v3_task_a_audit.py --check --check-docs
"$P" -O re/tools/v3_source_gap_audit.py --check
"$P" -O re/tools/check_evidence_ledgers.py --check --check-docs
cargo test --offline --test effect_drawer_truth
"$P" re/tools/self_audit.py --only godot
"$P" re/tools/hashmap_order_scene.py --check
"$P" re/tools/hashmap_order_scene.py --client "$PLAYER_CLIENT" --strict-main --all --check
```

## 233. 本机服务端重启与关房

〔观测〕[SG-05](../fixtures/v3_source_gaps.tsv) 覆盖 [B5](../fixtures/v3_gap_b5_game_server.tsv) 的六处差异，也包括 Teamwork 的 `gap_003`。B5 的源码栏保留 `3b9e203c` 的判断。`0x438830` 仍是拆开 72 B 闭包的标准库入口，实际工作在 `0x4500c0`。本次没有改动它的全局分类。

〔逐位〕[重启探针](../tools/server_restart_oracle.py)模拟线程创建和等待，直接在同一对象上交替调用 §51 的 `start` 与 `stop`。Linux 与 Android 所取字段、命令和调用序列一致。依次注入 65001、绑定错误、65002、端口发送端丢失、0 加等待失败。每轮读两次端口。成功值在停止后仍在，下一次创建线程前已清空（Linux `0x44fcae`，Android `0x483260`），此时三条通道也已就位。后端按钮每次创建新对象，单靠反复点击测不出旧端口残留。

〔观测〕以下七条工作线程路径只在 Linux 执行。用受控监听器、时钟和线程局部随机状态，记录执行位置与 `RandomState` 的首键增量。成功与失败的共同前缀依次为事件处理器 `0x450233`、模块容器 `0x450273`、时钟 `0x45034e` 和封禁表 `0x4503aa`。

| 路径 | 现场 |
|---|---|
| 省略端口、指定端口 | `0x4505ad` 或 `0x4506a4` 绑定时已取 5 次。成功后只在 `0x450737` 取一次本机地址。设置非阻塞时累计 7 次，`0x451a99` 报端口时 115 次 |
| 绑定失败 | `0x4529c2`、`0x4529db` 依次减少状态、房间信息的强引用。两计数从各 2 降至各 1 后才在 `0x452a1c` 报错。此时无需进入引用归零的慢路径 |
| 取本机地址失败、设非阻塞失败 | 在 `0x925430` 入口截停。前者为 `unwrap`，后者有专用错误消息。位置分别指向 `graphwar_server_connection_handler.rs` 的 50:59、68:76 |
| 命令暂空、发送端已断开 | `0x451c9a` 读到不同的错误标签 0、1，均经 `0x451ca5` 进入计算等待时间与睡眠的分支。两例各观测三次 16,666,666 ns 请求，在第四次取命令前截停 |
| 正常 `stop`、先排入 `stop` 再断开 | 两例都处理命令并睡眠一次。`0x45271a` 打印，`0x45278e` 移除玩家，`0x45279b` 派发事件，随后依次释放反向发送端、命令接收端、房间数据、端口发送端 |

〔推断〕替换仍运行的服务端而只丢弃命令发送端，旧线程可能继续占用端口。三轮空闲观测不能确定它最终何时退出。关房应显式调用 `stop_server`。正常返回和后端最终释放的调用证据见 §178、§231。测试用受控时钟结束轮询，不在宿主留下无人管理的监听器。

〔逐位〕Linux 固定时钟时在文件描述符 1 采集 [9 条记录](../fixtures/server_restart_truth.jsonl)中的日志字节。绑定失败与端口通道断开分别标 `:175` 和 `:176`，等待失败标 `:164`，正常停服标 `:336`。`0x515590` 在没有服务端时不打印。已有服务端而无端口时，首次连接另打印 `graphwar_backend.rs:142`，再次连接只打印后者。复原端[进程测试](../tests/server_restart_truth.rs)单独检查时间戳格式，比较余下字节。

〔观测〕隔离回环中，Linux 原版与两种复原构建经大厅、战役两条入口走通 §178。占用端口时依次打印 `:175`、`:142`，释放端口后重试成功，退出时打印 `:336`。三行都在标准输出。开发库另核对调用顺序与每帧槽位。`DEBUG_CLIENT` 和 `PLAYER_CLIENT` 分别指已导入的带 DWARF 开发客户端和玩家发行客户端。严格顺序检查按实际调用点识别线程入口，避免把绑定闭包泛型名中的 `game_server_thread` 当作调用者本身。

〔观测〕本次重跑[取号矩阵](id-lifetime.md)得到 68 份进程记录。58 份带跟踪的记录共 23,006 次取号，分段和总数均守恒，另 10 份不插桩。29 对中有 20 对报告差异。只看固定开局输入的 7 对，取号序列和分类计数均一致。G2b 两对和 G4 三对零发实验的所比字段均相符。`g4c_seedB_wait` 的首房第二条回合通知为 `(229,230)` 与 `(229,231)`，`g4c_paired_1turn` 的首房复原端多收到一条。这两组未固定机器人搜索输入。另按 §205 同时固定搜索输入和退出条件，4 间房每端 674 条规范化通知相符。两种测量的范围不同，不能单凭后者断定前两处差异的原因。各次自由对局的数字会变，`NEW_SUITE` 须指向新目录。

```bash
P=.reference/venv/bin/python
"$P" -O re/tools/server_lifetime_oracle.py --check
"$P" -O re/tools/server_restart_oracle.py --check
"$P" -O re/tools/v2_task_b_review.py --check
"$P" -O re/tools/v3_gap_b5_game_server.py --check
"$P" -O re/tools/v3_source_gap_audit.py --check
cargo test --offline --test server_restart_truth --test server_lifetime_truth --test server_loop_truth --test server_shutdown_truth --test server_worker_truth
"$P" re/tools/host_retry_scene.py --check --trace-debug --client "$DEBUG_CLIENT"
"$P" re/tools/host_retry_scene.py --check --client "$PLAYER_CLIENT"
"$P" re/tools/hashmap_order_scene.py --check --client "$PLAYER_CLIENT" --strict-main --all
"$P" re/tools/id_lifetime_probe.py --suite --client "$DEBUG_CLIENT" --out "$NEW_SUITE"
"$P" -O re/tools/id_lifetime_probe.py --check-raw "$NEW_SUITE"
"$P" re/tools/paired_turn_scene.py --check --client "$DEBUG_CLIENT"
"$P" re/tools/paired_turn_scene.py --check --client "$PLAYER_CLIENT" --wire-only
```

## 234. Teamwork 跨类标记与相邻入口复核

### 234.1 同一批地址的两次归类

〔观测〕[新表](../fixtures/teamwork_followup.tsv)从[固定样本](../fixtures/teamwork_coverage.tsv)选取 B 组全部 92 个跨类标记和 C 组 `region:gdext` 中 `0x440000..0x44ffff` 的 9 个未深查起点。另沿实测引用加入三个样本外入口。104 个地址各自落在独立的 Linux 2.0.60 FDE 起点。[生成器](../tools/teamwork_followup.py)在原机码上运行六组检查，生成时不读取现行分类。下表与 `92cfbeaf` 比较。

| 选样 | 起点 | 改变大类 | 标准库特化 | Godot 绑定 | 其他库与编译器胶水 |
|---|---:|---:|---:|---:|---:|
| B 跨类标记 | 92 | 68 | 45 | 5 | 42 |
| C 区域样本 | 9 | 8 | 7 | 1 | 1 |
| 表外关联 | 3 | 3 | 2 | 0 | 1 |

〔观测〕B 组另有 24 条仍属原大类，全部 92 条均补了具体用途。当前重选时，冻结的 6,099 个起点有 101 个变更 `cls/sub/layer`，A 组另有 142 个新入选起点。§230 的历史统计保留。此次复核后未知项 121 → 119（网络组 116、命令行组 3），已实现入口仍为 557。手写方法与编译器为游戏类型生成的释放代码分开计数。

### 234.2 判据和反例

〔逐位〕[标准库对照](../tools/teamwork_std_oracle.py)用 x86-64 Linux Rust 1.96.0（`ac68faa20`）分别生成按值和按引用的样本。仅归一化逐条解码并核验目标的 RIP 位移和外部直接转移的 rel32，保留内部跳转与立即数。26 个函数体归一后逐字节相同，覆盖本表 23 个入口及 3 处对照。`0x43c3c0 / 0x45f160 / 0x4da5d0` 与 B 组 `0x509340 / 0x5908b0 / 0x6ddcf0` 匹配按引用释放 `std::io::Error` 的 175 字节实现，候选 `Option<Box<dyn FnOnce() + Send>>` 是 96 字节。按值释放的 7 个副本均为 172 字节。编译器样本不确证原工程构建参数或唯一泛型类型。

〔观测〕`0x6b4b0b / 0x6b8b3d / 0x6dbc19` 经长度分支尾跳到 `0x6b4480 / 0x6b8700 / 0x6db1a0`。三个 288 字节实现都做 16 字节分块 ASCII 无视大小写比较，向量常量逐字节核对。实跑 256 组异或 `0x20` 字节对及不同长度的逐位错配。单字节 `X/Y` 由三个外层入口均判不等，直接调用内部函数却返回相等。另从 `draw_circle` 的 `0x9bb280` 到 `0x9302b0`，`-1.25` 得 `-2.0`，与 `floor` 相符，排除向零截断。

〔观测〕[分配与释放](../tools/teamwork_storage.py)核对 53 个入口，覆盖锁状态、引用计数、动态大小和对齐、容量、槽距、Godot 接口与线程本地存储。[游戏类型析构](../tools/teamwork_game_drops.py)另查 10 条。`0x419660 / 0x4da8f0` 由 `0x4138e0`、借用守卫中的带长类名及 `0x951168 → 0x3b9900` 确认为 `EffectDrawer`，排除同尺寸的其他类。`0x37d1d0` 与 `0x3c9950` 以 74 个事件标签和两种空值比释放序列。不同地址的等价代码不能据此认定为链接器折叠。

〔观测〕[请求头](../tools/teamwork_http_headers.py)按 Linux 与 macOS x64 两边的调用者、路径行号和操作数区分三个标准库特化、三个 `http` 实例，并以两处引用实参作反例。[流与参数](../tools/teamwork_io.py)对两端机器码喂合成数据。`0x6d23a0 / 0x6d2450 / 0x6d2540 / 0x6d2600` 分别读取两种 `FusedReader`，含向量读和标量读。`0x6d1340` 为 `Write::write_all` 特化，Linux 故障替身返回 errno 4 后重试、5 后返回。另核对释放与命令行参数名称。

〔观测〕[区域复核](../tools/teamwork_gdext_near.py)中，`0x442f90` 的表值为 56 字节 `EffectData`，重复插入同一键返回旧值。`0x446e30` 经 `0x9bbbf8` 调 `0x6db8d0`，8 个 HTTP 状态码中 418 返回 `Unknown`、451 返回 `Unavailable For Legal Reasons`。相邻可打印字符曾导致 Godot 误判。另纠正原 v3 层 `0x8d63f0` 的名称，不重复计入 104 条。两处模式实参均只取 `::` 两字节，5 个试例中 `alloc::vec::Vec<foo::Bar>` 得 `Vec<Bar>`，排除读取相邻版本字符串的解释。

〔推断〕表中 Linux 完整符号名按观测角色、同版具名参照和编译器样本推定。〔未知〕无法仅凭这些入口倒推全部类型别名、源码拼写、源码分区或所有异常路径。合成测试替代了外部 I/O、引擎对象和部分调用边界。

```bash
P=.reference/venv/bin/python
"$P" -O re/tools/teamwork_review.py --check --baseline
"$P" -O re/tools/teamwork_followup.py --check --check-global
"$P" -O re/tools/test_teamwork_followup.py
# 另核对固定工具链和 6 个依赖文件。目录按本机安装位置指定。
"$P" -O re/tools/teamwork_followup.py --check --check-global \
  --rustc "$RUSTC_196" --sources "$CARGO_REGISTRY_SRC"
```

## 235. Linux 诊断信号与回溯

〔观测〕[B3](../fixtures/v3_gap_b3_signal_handler.tsv)的 Linux 2.0.60 入口 `0x4b9490` 是 155 字节的独立 FDE。`GraphwarRootNode::ready` 在 `0x3a2e2b` 取其地址，经 `0x9ba7c0` 在 `0x3a2e41 / 0x3a2e4c` 注册 10、12，随后安装 panic hook，再进入上次报告处理。Android arm64、Windows x64、macOS 双架构 2.0.60 的同一入口均先安装 panic hook，未见这两次注册。〔推断〕源码采用 Linux 条件和 C ABI。〔未知〕原标识符、可见性以及注册代码是否由单独的辅助方法内联。

〔逐位〕[原机码探针](../tools/signal_handler_oracle.py)和[11 条记录](../fixtures/signal_handler_truth.jsonl)保留三次注册的参数顺序，模拟旧处理器、相同处理器和失败返回。注册返回值未改变后续步骤。处理器输出 `Signal <有符号十进制编号>\n`，在 `0x4b94c9` 强制抓栈，再按 Display 写 `Backtrace: <内容>\n`。两个输出都写 fd 1。模拟零帧时内容为 `unsupported backtrace`，合成游标并令符号解析失败时打印两行 `<unknown>`，尾部共两个换行，随后经 `0x4b94fe` 释放。

〔观测〕探针在抓栈锁 `0x9c3a10` 已占用时到达 `0x8f5d73` 的 futex 等待边界。在任一输出位置注入 `EPIPE` 都抵达打印失败 panic 入口，未执行系统等待和 panic 展开。〔推断〕信号打断持有同一把锁的线程时可能无法前进。[Linux 信号安全说明](https://man7.org/linux/man-pages/man7/signal-safety.7.html)解释了异步重入的限制。[Rust 的强制抓栈](https://doc.rust-lang.org/std/backtrace/struct.Backtrace.html#method.force_capture)不受回溯环境变量开关影响。

〔观测〕复原端在 `ready` 注册[适配器](../../compat/runtime/linux_signals.rs)，回调只用原子操作暂存编号。`process` 取出一批请求，依序调用 [`backtracer::signal_handler`](../../src/backtracer.rs) 输出并抓栈。适配器在 64 位目标最多暂存 63 次，队满时舍弃新到请求。对操作系统已经合并的信号无从补计。扩展退出时仅在处理器仍属本扩展时恢复先前的信号配置。重复安装、被其他处理器接管、队满、清空和再次安装由独立测试子进程验证。

〔观测〕[场景对照](../tools/signal_scene.py)只在独立回环网络内以空用户目录启动子进程，用 pidfd 向自己的测试进程逐次发 12、10、10。`RUST_BACKTRACE` 与 `RUST_LIB_BACKTRACE` 都设为 0。在主线程暂停一帧期间，原版在恢复前打印，开发版和玩家版在恢复后打印。各端三次都输出正确信号编号和非空回溯。**复原端抓到的是处理请求时的主循环栈**。主循环卡死时无法及时响应，不能用它替代原版现场栈。未测试所有并发时序和卸载中信号竞态。

〔观测〕[现行差异表](../fixtures/v3_source_gaps.tsv)保留 `SG-03` 为 `open-src-fix`、行为部分一致。现行 `L6-v2-d34` 用 `entry:no-loc` 登记该入口，移除曾进入名称列的 CSV 引号。v2 原始缺口及 §229 的交付数不变，A3 现行格式与子类问题由 15 变为 14。Linux 全局表首次在 v3 后回到 `real-missing = 0`。这项计数不判定抓栈时机、同名方法的内部缺口、未知起点或平台差异。

```bash
P=.reference/venv/bin/python
"$P" -O re/tools/v3_gap_b3_signal_handler.py --check
"$P" -O re/tools/signal_handler_oracle.py --check
"$P" -O re/tools/v3_source_gap_audit.py --check
cargo test --offline -p gw2-rebuild linux_signals::tests
# 在仅启用 lo 的独立网络中，分别传入已经导入的两个客户端目录
"$P" re/tools/signal_scene.py --check --client "$DEBUG_CLIENT"
"$P" re/tools/signal_scene.py --check --client "$PLAYER_CLIENT"
```

## 236. 崩溃报告的启动与发送

〔观测〕Linux 2.0.60 的 `GraphwarRootNode::ready` 在 `0x3a2e4f` 调 `0x4b8bd0` 安装 panic 钩子，在 `0x3a2e7e` 调 `0x4c5fa0` 检查旧报告，之后才写就绪日志。地址实参取自根节点 `+0x1600` 的 32 字节，`+0x15e0` 单独存放 Broker 地址。[B4](../fixtures/v3_gap_b4_crash_reporter.tsv)列出五份原件的对应入口。以下执行结论限 Linux。

〔观测〕[19 组原指令执行](../fixtures/crash_startup_truth.jsonl)把 `init` 产生的两份地址带入另一台模拟器的 `ready`，经原版安装器、发送器、线程创建路径和虚表跳板到 `0x438220`。文件接口、时钟、网络和系统线程用桩。测试指定在就绪日志后运行工作线程，原版只分离线程，不保证这个先后顺序。交换地址或截短交给线程的正文时，两项负控各在相应交界处失败。

〔逐位〕合成正文 20 字节。短写 3 字节后收到 `EINTR`，再写 1 和 16 字节，拼接结果与原文一致。另两例在读取后让原版钩子把文件追加至 131 字节。写完旧的 20 字节后，`0x438628` 调 `0x4c5e60` 清空全部 131 字节。写 3 字节后遇到 `EACCES` 则保留 131 字节。〔推断〕真实并发追加可能丢失，部分写出后再启动也可能重发。

〔观测〕[回环对照](../tools/crash_startup_scene.py)使用各自全新的用户目录、合成日志和临时端口。调试版及玩家版分别与原版对照 9 例，比较接收字节、文件残余和发送日志（略去时间并替换端口）。缺文件、空文件和全空白均不发送。IPv4、IPv6 下划线别名与全局模式的显式地址均发到指定接收端。实际 `FileAccess` 样本去掉开头的 UTF-8 BOM，保留 CRLF，在首个 NUL 处截断。连接遭拒保留原文件。接收端没有回复，成功写入后仍清空文件。

〔观测〕另 4 项控制检查复原端的开关。未设置 `GW2_CRASH_REPORTS` 或值为 `yes` 时，两边都指定回环地址，只有原版发送。复原端 `direct` 对缺失地址和无效的 `off` 均不发送。`global` 允许原版的回退流程，显式地址无效时也可能查询目录。只有地址查询走 HTTPS，正文经明文 TCP 写出。10 秒是连接超时。复原端保留线程句柄以便扩展卸载时回收。[SG-04](../fixtures/v3_source_gaps.tsv)保留为行为部分一致。

〔未知〕未向外部服务发送任何报告。目录响应、真实服务端处理、非 Linux 的运行时结果、线程调度和并发卸载仍待验证。

```bash
P=.reference/venv/bin/python
"$P" -O re/tools/v3_gap_b4_crash_reporter.py --check
"$P" -O re/tools/crash_startup_oracle.py --check
"$P" -O re/tools/test_crash_startup.py
cargo test --offline --test crash_report_truth --test panic_hook_truth
# 只在启用 lo 的独立网络命名空间中，传入已导入的两个客户端目录
"$P" re/tools/crash_startup_scene.py --check --client "$DEBUG_CLIENT"
"$P" re/tools/crash_startup_scene.py --check --client "$PLAYER_CLIENT"
```

## 237. 未定入口与区域推断的复核

### 237.1 样本与现行结论

〔观测〕相对 `9129b1cb`，Linux 2.0.60 的 13,263 个起点集合不变。[389 条新记录](../fixtures/entry_review.tsv)来自两次历史筛选。v3 暂留的 121 项中，§234 已核两项 ASCII 比较，余下 119 项分为标准库特化 54 项、其他库或编译器生成的代码 65 项。[M6 投影](../fixtures/teamwork_coverage.tsv)另提供 C 组 270 条先前只按区域归类的记录。以下数字按起点计数。

| 原范围 | 数量 | 本次依据 |
|---|---:|---|
| v3 命令行 | 3 | [错误格式化、颜色和别名](../tools/clap_calls.py) |
| v3 网络区域 `0x52 / 0x53` | 31 | [两份原件的调用与生命周期](../tools/runtime_calls.py) |
| `0x59 / 0x81` | 17 | [客户端、请求与调试格式](../tools/net_helpers.py)，各执行 9 个入口，余 8 项看调用、布局与符号 |
| `0x67 / 0x6a` | 28 | [HTTP 扩展、线程状态和 URL 辅助](../tools/support_67.py) |
| `0x6b` | 21 | [HTTP 头、缓冲和容器](../tools/headers_6b.py) |
| `0x6d` | 17 | [读取、投递与释放](../tools/io_6d.py)，含 9 组独立编译对照 |
| v3 余下两个 `0x67` 与 C 组 `region:third` | 2 + 3 | [标准库同体对照](../tools/library_writers.py) |
| C 组 `region:gdext` | 267 | [Godot 接口、标准库和指令内切段](../tools/teamwork_gdext_catalog.py) |

〔观测〕C 组 337 条 `region:gdext` 中，M6 已深查或获外证 61 条，§234 核了 9 条。本次 267 条中 210 条保留 Godot 归属，43 条转标准库，10 条转析构胶水。另 4 个起点 `0x890228 / 0x8a83e0 / 0x8a85f1 / 0x8a8d47` 在指令内部。263 个独立 FDE 中，228 个有 Intel Mac 具名方法佐证，35 个由 Linux 侧取证。表中 `mac_x64` 也会记录父入口或同族方法，不能直接数有地址的行当作独立的同名方法。

〔逐位〕Linux 的 `0x6785a0 / 0x67fa00` 和 C 组 `cl_0558` 四条，与已核的 `0x47f520 / 0x8dc250` 及 rustc 1.96.0 的 `DefaultHasher` 标准库调用样本均有 471 字节全同，未屏蔽位移。同尺寸的 `0x4b8210 / 0x514b40` 被排除。〔推断〕接收者的完整类型名仍有歧义。C 组四条中的 `0x8a9f50` 已在上表 267 条内，另三条原属 `region:third`。

### 237.2 三处旧勘误

〔观测〕以下三条另在原生成器中修正。连同上表，共有 392 行发生变化，其中 180 行改了 `cls`，未增加 `implemented`。两份原件指 Linux 和 Intel Mac 2.0.60。Linux 的完整名称均保留为推断。

- [v2 E3](../fixtures/v2_task_e13_short.tsv) 的 `0x670360` 曾因调用链下游字符串被归入 TLS 库。`0x670120` 构造两种 HTTP 扩展对象，64 字节的单项表 `0x971160` 和 80 字节的链表项表 `0x971138` 分别在槽 `+32` 放入 `0x670360` 与 `0x670270`。两处调用 `0x669d20`。Mac `0x2dec30` 名为 `ExtraEnvelope<HttpInfo>::set`。两端原指令按旧项、新项的顺序把同一份 `Extensions` 传给插入桩。负控拒绝同表的克隆槽和链表项的设置槽。
- [v3 E](../fixtures/v3_task_e_ruststd.tsv) 的 `0x8600c0` 是 `Colorizer::print`。上层 `Error::print` 在 `0x436f17` 先调用 `with_content`，再于 `0x436f20` 经 `0x9bb8c8` 进入该方法。两端各跑 24 例，替换锁、流构造器和底层写入，核对两个输出流、三种颜色策略、直接或去色写入、成功或错误返回及锁计数。未写真实终端。
- 同表 `0x8656b0` 原按下游相似度函数命名。实际先消费一次命令名，再从 `0x8657c1` 进入别名迭代器 `0x884a40`，两段分别对应 `Chain::try_fold` 和 `Map::try_fold`。原件测试还检查了严格大于 0.7 的分支。

### 237.3 统计限制和复跑

〔观测〕在 `b60517f1`，`unknown = 0`，`implemented = 558`。当时有 4,682 条区域推断、621 条邻居传播，分母外 F2 仍有 874 条预分类。按 M6 的旧条件重选，6,099 条原样本中有 371 条的类别、子类或证据来源改变，A 组新增 165 个候选。重选只用于列出后续检查对象。

〔观测〕A4 仅扫描未定和启发式判缺的起点。`9129b1cb` 的 19 条候选已在本轮复核，现行表为空。检查器仍模拟 `0x43c3c0` 的旧状态，从真实工具与夹具中找回该地址。合成样本把 Android 同址和 FDE 右端点明确放入目标集合，确保扫描器实际执行过滤。〔未知〕这些检查无法排除已归类的包装函数内部还有游戏逻辑。

```bash
P=.reference/venv/bin/python
"$P" -BO re/tools/entry_review.py --check --check-global
"$P" -BO re/tools/test_entry_review.py
"$P" -BO re/tools/v2_task_e13_short.py --check
"$P" -BO re/tools/v3_task_e_ruststd.py --check
"$P" -BO re/tools/v3_cross_ledger_scan.py --check
"$P" -BO re/tools/check_evidence_ledgers.py --check --check-docs
"$P" -BO re/tools/teamwork_review.py --check --list-new
# 可选，RUSTC96 指向 Linux x86_64 的 rustc 1.96.0，SOURCES 为 Cargo 本地源码目录
"$P" -BO re/tools/entry_review.py --check --check-global --rustc "$RUSTC96" --sources "$SOURCES"
```

## 238. 房间目录线程的两种失败

〔观测〕[启动探针](../tools/broker_spawn_oracle.py)在原版 Linux 和 Android ARM64 的 `GraphwarServerBrokerHandler::start` 内接管 `pthread_create`。两端使用同一合成地址。创建失败分别返回 11、13，成功则在父线程分离句柄后手动执行原始虚表入口。没有创建真实线程，也不访问目录。

| 步骤 | Linux 2.0.60 | Android 2.0.60 |
|---|---|---|
| 启动、标准库、系统层 | `0x4587f0 → 0x439260 → 0x8f6980` | `0x489fa8 → 0x48f2c4 → 0x80d10c` |
| 取消、释放任务 | `0x8e5ad0 → 0x43c160 → 0x43c740` | `0x7ff870 → 0x492ec4 → 0x4935e8` |
| 失败调用点、`unwrap_failed` | `0x45889e → 0x925430` | `0x48a058 → 0x836d90` |
| 成功分离、入口、线程体 | `0x45fca0`、`0x43b210 → 0x437ce0` | `0x493bec`、`0x491590 → 0x48e130` |

〔观测〕两端任务虚表均给出 80 字节、对齐 8。第 40 字节起是 32 字节的地址选项，+72 为共享连接。创建失败时连接强计数先从 2 降到 1，再释放线程结果并进入 `failed to spawn thread`，调用源均为 `library/std/src/thread/functions.rs:131:29`。〔逐位〕比较了地址选项、错误码编码及异常消息。〔未知〕探针停在展开前，未判定宿主最终会退出还是捕获异常。

〔观测〕成功对照在连接入口核到 60 秒超时，再模拟 TCP 拒连。两端都只向标准输出写出源行 62 的连接错误，线程正常返回，连接强计数回到 1。普通拒连不触发上述线程启动异常。

〔观测〕`b60517f1` 用 `Builder::spawn` 接收错误，将创建失败和已有处理器都返回为 `false`。[回归用例](../tests/graphwar_server_broker_handler.rs)只限制一次性 Linux 子进程的虚拟地址空间。对照线程返回 `EAGAIN` 时，旧实现返回 `false`，改用 `thread::spawn` 后捕获相同的失败消息前缀，处理器槽仍为空。成功、重复启动和已关闭的回环端口另测。

〔观测〕Linux x86_64 玩家版不再跨线程传递开发用的诊断引用与可调超时。检查优化构建的 `spawn_unchecked` 任务，分配从 104 降至 80 字节，虚表大小 80，入口取连接的偏移为 +72。〔未知〕复原端仍可通过 `BrokerEndpoint::Directory` 持有自定义目录 URL。相同大小和偏移不能证明整个枚举的字节或源码类型一致。实际点击按 §156 的 8 种参数复测，使用本地目录与不转发的代理。

〔观测〕把创建子进程的回归和 UDP 立即重绑放在同一测试程序时，二者并行 150 轮有 2 轮重绑遇到 `EADDRINUSE`。UDP 单测和只搭配另三项 LAN 用例各 150 轮都未复现。已将子进程测试移入目录服务测试程序，保留立即重绑断言。默认和 `gdext-bindings` 两种配置下，分别重复 150 轮全套 LAN 用例和线程创建失败用例，均通过。〔未知〕未跟踪内核描述符的具体交接时刻。

```bash
.reference/venv/bin/python -BO re/tools/broker_spawn_oracle.py --check
cargo test --offline --test graphwar_server_broker_handler --test lan_broker_live_truth
cargo test --offline --features gdext-bindings --test graphwar_server_broker_handler --test lan_broker_live_truth
```

## 239. 对象的字段位置和释放次序

〔观测〕[释放探针](../tools/owner_drop_oracle.py)以合成对象执行 Linux 和 Intel Mac 的 2.0.60 原件以及复原端 Linux 优化玩家库。三者各 24 例。用分配器参数、引用计数写入、回调析构和资源归还入口区分各字段。以下偏移单位为字节。表内只列实际观察的先后关系。

| 对象 | Linux / Intel Mac 入口 | 正常释放次序 |
|---|---|---|
| `EffectDrawer` | `0x3b9900` / `0x40300` | Base +24，组内粒子和表 +48，待处理 ID +0，障碍 +96，时钟 +104 |
| `GraphwarButton` | `0x3ba1a0` / `0x40a90` | Base +112，回调和向量 +56，字符串 +136、+144 |
| 贴图 `RcInner<RefCell<GraphwarTextureLoader>>` | `0x3b8300` / `0x117da0` | 外层 +24 起的前 11 张表，+600 起的六个图标，最后 +552 的聊天表 |
| AI 未开工的任务 | `0x43bbc0` / `0x27670` | 发送端 +0，掩膜 +16，五个 Arc +64 到 +96，种群 +40 的词元和外层向量 |

〔逐位〕在各自地址空间核对非空容器归还的指针、大小和对齐。16 组特效覆盖 Rc 计数 1 或 2、粒子表空或有值、待处理队列有无容量、两份缓存有无。队列长度为零、容量为 3 时仍归还 12 字节。按钮两例均放入两个回调，逐个析构，未执行点击。贴图四例分别从内层和释放最后引用的入口 `0x526d80` / `0x84890` 开始，区分图标仍有持有者和需要销毁。AI 两例分别使用空和非空种群。

〔观测〕把 `171cb212` 的 Linux 玩家库作为旧版对照，四个类型均因次序不同被拒绝。旧版先清待处理队列再释放 Base，先清按钮回调再释放 Base，先清聊天表再释放图标，先清种群再释放五个 Arc。当前用 Rust 字段声明次序表达上述释放关系，编译时独立核对物理偏移。特效节点不再嵌套三字段的离线测试结构。〔推断〕满足这些约束的源文件声明并不唯一。〔未知〕未验证异常展开、真实引擎销毁回调的内部过程和可见影响。

〔观测〕[原版 AI 线程对照](../tools/computer_player_oracle.py)另测已开始的任务。以固定时钟执行 `0x438780 → 0x47a300`。`0x51eb90` 以相反次序递减五个 Arc，随后进入 `0x51b440` 或 `0x51d080`。两种模式均在 `0x47a436` 调 `0x3f27d0`。若保留任务后、执行前已移除玩家，`0x47a448` 起在工作线程内回收未送达的种群，之后释放计算器、掩膜和发送端。接收端存活时，种群由接收方接管，在测试推进一次 tick 并移除玩家后已释放。这里没有普通按钮回调的发送失败 panic。未模拟真实线程调度。

〔观测〕§34 的场景复测中，原版与开发端对四次构造分别调用 `thread_rng` 160、192、384、192 次，两端各重画 89 次，步进观测分别为 144、147 次。检查逐次借用、时钟值与重画，未要求两进程的总 tick 数相同。另核对绘制 5 个多边形、30 个坐标字及 142 个 SVG 路径和一个别名。

```bash
P=.reference/venv/bin/python
cargo build --release --locked --offline -p gw2-rebuild --no-default-features --features player-build
# 可另加 --previous 指向 171cb212 以同一工具链构建的未剥符号 Linux 玩家库
"$P" -BO re/tools/owner_drop_oracle.py --check --player "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
"$P" -B re/tools/computer_player_oracle.py --check
# 下列场景使用已导入的 Linux 开发版客户端
for tool in effect_process_scene effect_scene texture_paths_scene; do
  "$P" -B "re/tools/$tool.py" --check --client client
done
```

## 240. 射击计算器和路径结果

〔观测〕Linux 2.0.60 的两个调用点都用 `rdi` 接收输出向量，用 `rsi` 传入 `GraphwarShotCalculator`。房间在 `0x47155d` 分配 48 字节保存障碍表的独立副本及共享头。`0x471825` 把栈上 `rsp+0x48` 的计算器传给 `0x3c2bc0`，其 `+8` 指向该分配。`0x471ad6` 销毁同一计算器，结果保存在游戏状态管理器 `+48`。评分在 `0x51a9a1` 传入进化器 `+24` 的内嵌计算器，析构 `0x47da3f` 也转入 `0x47d6a0`。旧 [E7/E8 窗口](../fixtures/struct_audit4.tsv)混入连续记录和栈工作区，按原先要求的独立分配尺寸仍记未知。

| 对象 | 2.0.60 所见字段，偏移用十进制 | 复核依据 |
|---|---|---|
| `GraphwarShotCalculator` | `+0` 步长，`+8..48` 六个共享句柄依次指向障碍、位置、生命、回合、函数、队伍。`+56..59` 为挖洞、模式、截断、计数 | macOS 两架构具名释放目标及四份原件的引用计数写入。首项为 `Arc<Mutex<GraphwarObstacleData>>` |
| `graphwar_shot_calculator::FunctionResult` | 32 字节。点列三个机器字，`+24` 射手，`+28` 左行标志 | Android 与两份 Mach-O 的 `IntoIter` 析构，以及四份原件写入和搬运 |
| `graphwar_function_evolutionator::FunctionResult` | 48 字节。函数、评分、距离、有效命中数、穿障点数 | [评分写回](../fixtures/struct_audit.tsv)及 [种群析构](../fixtures/v3_task_f1_hrest_2hop.tsv) `0x400a40` |

〔推断〕进化器内相邻字段给计算器留出 64 字节，复原端也按这个尺寸检查。原始字段名、枚举分支名、方法的接收器语法及路径分支有无单独包裹层仍未知。开发端保留 `ShotConfig` 兼容名，构造时首个共享句柄中须提供 `GraphwarObstacleData`。旧 AI 类型名 `Individual` 已改用所在模块的 `FunctionResult`。

〔逐位〕[四端执行](../tools/shot_state_oracle.py)分别调用 Linux `0x3c2bc0`、Android `0x3b5770`、Intel Mac `0xdeea0` 与 ARM Mac `0x9dc00`。四种配置各有两名反向射手。每条路径初始 55 点，阻挡样本在首点截断。逐条比较最终点列原始字节、600,000 字节障碍掩码及事件有效字段。每次执行内，转移前后的前 29 字节相等，点列在结果析构时释放。中间迭代器另测余 0、1、2 条路径的释放次序。跨运行不比较指针或填充。

〔观测〕[优化版对照](../tools/shot_player_oracle.py)使用同一组输入，客体内存预填 `0xaa`。`0dadaa60` 的两个方向字节保留填充值，采样入口未持有三把锁。当前玩家库写入 `0/1`，四组结果与原件一致，六把锁的操作顺序与 Linux 原件一致。查表、采样、碰撞和排序执行库中指令，固定桶序、线程局部存储、内存服务、熵源和宿主 `floor/ceil` 由探针提供。Linux 左右两场原版房间在 `0x471953` 和 `0x472824` 仅读取四字节射手编号，尚未观测到结算读取 `+28`。方向用于前面的目标扫描，详见 [开火流程 §7](05-shot-pipeline.md#7-结算结果与目标扫描)。

〔逐位〕Linux `0x51a750` 和上述玩家库的 `score_function` 另以 101、102 两个射手，普通和微分两种模式，穿障开关及 `0`、`x+0.125` 两个已解析函数交叉测试。步长 `0.25`，共 16 组。每组返回的 24 字节（总分、距离、命中项、穿障点数）及锁操作与采样顺序一致。函数表保留对应射手的独立副本。〔观测〕输入的可选文本与点列使用 `Some` 空缓冲区。原版的 `None` 容量标记为 `1 << 63`，这次用 rustc 1.100.1 构建的玩家库析构时按 `u64::MAX` 判空。直接移植原版内存会让探针误报无效释放。

〔观测〕[任务跟踪](../tools/evolution_snapshot_oracle.py)执行普通和微分模式各两种穿障设置，另测十个局面。`0x479757..0x479e20` 让房间障碍表的临时强引用活到任务写回，复制完掩码即释放锁。`0x51a750` 分开锁定清表和写入，查询射手和各条命中、未命中时逐次锁定队伍表。`0x3c2dc9..0x3c31b0` 依次锁函数、位置、队伍，采样后逆序释放。缺任一条目也先查齐三项。每条轨迹先在位置和生命锁内收集接触，解锁后在 `0x3c472e` 并入总表。未验证并发争用或中毒锁。

〔逐位〕[双端夹具](../fixtures/evolutionator_truth.jsonl)在原 65 组基础上增加 6 组，旧字段保持一致。71 组有 79 条路径，63 条右行、16 条左行。`cross_rl` 两名射手位于 `(−1,0)` 和 `(1,0)`，步长 `0.01`。射手次序和位置表遍历次序均为 102、101，命中却依次为 `(101,166)`、`(102,166)`。旧测试按目标桶序重排同下标命中，会将这两项颠倒。`center_rl` 在原点加靶后先保留一条 `(103,59)`，随后仍是这两项。另两组覆盖排序前 20 和 21 条接触。详见 [§80](#80-命中排序和去重)。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
P=.reference/venv/bin/python
cargo build --release --locked --offline -p gw2-rebuild --no-default-features --features player-build
# 可另加 --previous，指向相同工具链构建的 0dadaa60 未剥符号玩家库
"$P" -B re/tools/shot_state_oracle.py --check --player "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
"$P" -B re/tools/evolution_snapshot_oracle.py --check --trace
"$P" -B re/tools/evolutionator_oracle.py --check
for table in tsv tsv2 tsv4; do "$P" -B re/tools/struct_audit.py "$table" --check; done
cargo test --offline --test evolutionator_truth --test computer_player_truth --test room_cycle_truth
```

## 241. 从求解到回合结束的轨迹与引用

〔观测〕[结算对照](../tools/result_lifetime_oracle.py)与[§166](#166-发射求解与结算时使用的管理器)使用同一套管理器编号。Linux 原件和[未剥符号玩家库](../tools/player_client_machine.py)各自构造含 22 个管理器的客户端，置 #7 的服务端角色位，经实际查表、请求处理、订阅回调、队列和序列化代码跑到回合结束。时钟、内存服务和熵输入由探针提供，无传输层。与[§240](#240-射击计算器和路径结果)的孤立求解互补。

〔观测〕在原件保留三处 `RandomState` 助手，给 `0x94ecd0` 返回同一线程的 TLS 块和槽偏移。两端逐表比较位置、生命、回合、函数、队伍的密钥对。熵首字 77 和 5 分别使回合表取 `(141,45678)` 和 `(69,45678)`，产生相反的射手次序。旧房间夹具分别控制各表的键，保留为另一组实验。

- 〔观测〕`fire_functions`（`0x470eb0`）逐个校正射手，`0x47136f`、`0x471384`、`0x4713a1` 先后放下函数 #8、队伍 #10、位置 #6 的强引用。队伍借用早已归还。求解后 `0x471976` 分配副本，`0x4719f0..0x471a26` 复制点列，`0x471a30` 才查 #8。发布 `FunctionPoints` 时表内还没有新点列，发布 `FunctionActive` 时激活刻已经写入，两次均持有函数锁。
- 〔观测〕状态管理器 `+48` 保存求解结果。连接 12 确认两次后仍只等 11，原向量和点列均在。11 确认后按路径顺序释放各点列，再释放结果向量。函数表的副本在命中或挖洞时仍在原地址且内容不变。
- 〔观测〕`execute_results`（`0x472470`）首先取时钟 #1，`0x47271f` 写入回合结束排期，`0x472728` 才放下引用。每个有效分支另取时钟。路径依次释放 #14、#8、#1（`0x4729f1..0x472a1e`），有死亡特效的命中释放 #14、#17、#6、#11、#1（`0x472e66..0x472ebe`），挖洞释放 #12、#1（`0x472d27..0x472d3f`）。

〔逐位〕起始 120 tick。5 组共处理队列 84 次，按顺序核对 355 条序列化事件、各点列、结算前后的 600,000 字节掩码。〔观测〕从两个函数入口到各自最后一次状态发布，十个管理器的 236 次强引用计数写入及入队时借用均一致。另查触发前一刻和触发当刻。引用计数统计不含结束回调。

| 输入 | 路径或接触 | 写入持久状态 | 结束触发 |
|---|---|---|---|
| 无墙，两种射手次序 | 各 3,094 点，每列 49,504 字节，两次命中同为下标 811 | 206 仍存活，207 同时死亡 | 343 进入结算 |
| 半径 1 的墙 | 下标 315、321 停止，保留 316、322 点 | 189 未变，190 挖洞 | 250 进入下一轮 |
| 缺射手位置 | 无路径，跳过同步 | 无命中和挖洞 | 121 进入下一轮 |
| 注入空路径 | 有路径项，零点 | 激活刻 180，无爆炸 | 240 进入下一轮 |

〔观测〕负对照 `0ea169e4` 在第一组仍给出相同的序列化事件，查 #8 时副本尚未就绪，校正、排期及特效入队时少持有强引用。〔未知〕空路径在正常房间是否可达，以及引用时序差异对并发或重入的影响。此实验未比较填充、跨进程地址或墙钟耗时。

`-O` 下 Python 会删去 `assert` 的整个表达式。客户端和状态回调探针中查表、取出事件、移除模拟导入及处理启动队列的操作已移至常规执行路径。用两种模式复跑，防止漏掉首条 `Connecting`。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
P=.reference/venv/bin/python
cargo build --release --locked --offline -p gw2-rebuild --no-default-features --features player-build
# 可另加 --previous，指向相同工具链构建的 0ea169e4 未剥符号玩家库
for mode in -B -BO; do
  "$P" "$mode" re/tools/result_lifetime_oracle.py --check --player "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
  for name in game_client state_callbacks result_scope room_cycle; do
    "$P" "$mode" "re/tools/${name}_oracle.py" --check
  done
done
"$P" -B re/tools/result_scope_trace.py --check
```

## 242. 轮转时的生命查询和回合借用

〔观测〕[轮转探针](../tools/turn_lifetime_oracle.py)在两份 Linux 库中各建 22 个管理器，取[§13](#13-开局回合与单位归属)的 20 组名单，各跑六次 `next_turn`。将初始熵首字设为 12281，实际读出回合表键 `(12345,45678)` 后才与原版夹具逐项比较。此处没有重放接入回调。名单、移除通知、存活和计时用实际入口处理。

| Linux 2.0.60 路径 | 生命管理器 #11 的共享借用 |
|---|---|
| 顺序轮转 | `0x4641ff` 在递增玩家游标前借用一次，可跨多次士兵检查。移除后留在出场表里的玩家也经过这一步。跳至下一人前在 `0x464293` 归还，选中时在 `0x4643e0` 入队后于 `0x4643ea` 归还 |
| 同时轮转 | `0x463fac` 按士兵借用。未命中在 `0x463fc3` 归还。命中在 `0x464090` 入队后于 `0x46409a` 归还。全员不可用时 `0x46403c` 发 `(player,0)`，此时借用已归还 |
| 计时 | `0x46441c` 解回合锁，`0x46442e` 放下 #11 强引用。依次取时钟 #1 和模式 #15，再于 `0x4644a1` 取得回合锁，发布 `EndOfTurnInfo` |

〔逐位〕120 次轮转的前后名单、游标、310 次判活的士兵编号、当前玩家和士兵列表、计时器两字及队列载荷与原版夹具相同。两份库另比较实际序列化字节。〔观测〕共 266 次借用，132 次公告选中的士兵，24 次公告 0，120 次发布计时。`9f3b0a3c` 两种模式都按士兵查表并立刻归还，16 组的借用顺序有差异，其中 14 组在事件入队时仍可识别。另两组是顺序模式下全灭与没有生命记录，不能只查入队点。

〔观测〕直接调 `next_turn` 不经过调用者对 #13 的借用，另核两条路径。

- 开局 `0x46f690` 在 `0x470266` 转入首次轮转。[开局探针](../tools/turn_manager_oracle.py)检查发布 43 和 49 时 #13 独占，写入等待状态时已归还。
- [§241](#241-从求解到回合结束的轨迹与引用)的墙、缺位置和空路径三组触发下一轮。`0x475d85` 查 #13，`0x475da6` 开始独占，`0x475db5` 调 `0x463da0`，`0x475dba` 归还。`0x475dc6` 经槽 `0x9bb0b8` 调 `0x4780c0` 写入等待状态，`0x475dd1` 才放下强引用。五组最后一次事件处理合计另有 108 次管理器计数写入，包含两组直接进入结算。旧版在后三组只共享借用 #13，调用状态切换前已放下引用。

〔推断〕两个调用者均按独占借用复原为 `next_turn(&mut self)`。原始接收器语法未确定。顺序与同时模式在该方法内分别实现。旧的 `rotate` 和 `select` 只供[离线测试模型](../scaffold/turn_probe.rs)使用。测试模型能核对名单，无法验证优化库的实际借用范围。未验证锁竞争、并发中毒或玩家可见影响。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
P=.reference/venv/bin/python
cargo build --release --locked --offline -p gw2-rebuild --no-default-features --features player-build
# 轮转探针的 --previous 使用 9f3b0a3c。结算探针仍使用 §241 的 0ea169e4。
for mode in -B -BO; do
  "$P" "$mode" re/tools/turn_manager_oracle.py --check
  "$P" "$mode" re/tools/turn_lifetime_oracle.py --check --player "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
  "$P" "$mode" re/tools/result_lifetime_oracle.py --check --player "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
done
PYTHONPATH=re/tools "$P" -BO -m unittest test_guest_map
```

## 243. 半格遍历的键、借用与释放

〔观测〕[网格探针](../tools/path_grid_oracle.py)直接执行 Linux 2.0.60 的 `0x467530`。[§224](#224-普通房间的路径与重排) 在这个边界提供路径表，本轮从位置和障碍像素开始。优化版从原版复制位置表、哈希种子、桶序和遮罩，用自己的类型标识、虚表和模块检索。表内结果按起点 ID 比较，独立生成的结果表之间不要求桶序相同。

| 操作 | Linux | Mac Intel | Mac ARM64 | 每个架构的静态调用点数 |
|---|---|---|---|---|
| `calculate_paths` | `0x467530` | `0x13fb60` | `0x11e8a0` | — |
| `HashMap<V32, u32>::insert` 占位 | `0x43fd40` | `0x109b70` | `0xac360` | 1 |
| `HashMap<V32, ()>::insert` 已见 | `0x4421a0` | `0x109d10` | `0xac520` | 4 |
| `HashMap<u32, Vec<u32>>::insert` 结果 | `0x440280` | `0x10bbf0` | `0xad780` | 1 |
| `RawVec<T>::grow_one` | `0x460d00` | `0x594c70` | `0x4c7fc8` | 6 |

〔观测〕Mac 两架构的键均具名 `graphwar_path_calculator::V32`，扩容入口各有 `V32` 和 `vector2d::Vector2D<i32>` 两个符号。Linux 经 `0x9bbde0` 两处、`0x9bbe58` 四处调用同一入口。前一组构造方向向量，后一组供栈使用。〔推断〕栈用 `V32`，方向用一对分量。原字段形式、方向的确切类型及两个槽的类型分配〔未知〕。Mac 限静态核对。

〔逐位〕两种插入经 `0x47e750` 在 `0x47e7b4/0x47e7ca` 调 `0x47f520`，先写 x 再写 y，各 4 字节。4 组种子 × 9 对坐标含负数和 `i32` 极值，两条路径在原版、`795b8b1f` 的元组键与本轮具名键上写入边界、字节和返回的 64 位值相同。8 对交换分量的结果均不同。改走原件 `0x47e5f0` 一次写同样的 8 字节，36 个结果也相同，仅凭返回值无法区分写法。

〔逐位〕空表、十字、同格两种种子、两角、折返和九格开口共 7 图，22 个起点的有序 ID 向量、167 次查询的中心坐标与旧、新两版均相同。〔观测〕在 `0x467e55/0x4680a1/0x4682e4` 已见则跳过插入。折返与九格旧版仍调用 43、155 次插入，新版与原版各为 35、105 次。

〔观测〕原版先取位置句柄，再建结果表。外层遍历持有共享借用。每个起点另取位置、障碍句柄，在收集 ID 和查单个坐标时位置借用深度分别为 2、3。起点查询借用深度为 2。每次障碍查询在 `0x467bd2..0x467c0c` 单独借还。方向、已见表、栈、占位表依序释放，再归还障碍和位置句柄，最后在 `0x467b3b` 插入结果。探针按角色比较 1,254 次计数写入、建表、初次扩容、查找、入表与释放事件，不比较堆地址和分配器内部重哈希。

〔观测〕仅在起点查询时换成不存在的 ID，原版从 `0x46793b` 经 `0x4686d3` 到 `0x925410`，定位 `src/graphwar_path_calculator.rs:86:70`。优化版也到 `Option::unwrap` 失败入口，旧版为 `expect`。合成对照在入口即停。正常生成中能否触发〔未知〕。

〔观测〕[全局表](../fixtures/global_triage.tsv) 中已见和结果两个入口从区域推断改为 `L6-grid`。M6 原审计也把两项判为标准集合。按旧条件重选，6,099 项中 373 项的分类、子类或证据层改变。样本外 A 组从 165 增至 166，仅因 `0x460d00` 的两个候选中出现项目类型。v3 的 970 项中该项从唯一改为共址，明确列出边界的有 349 项，直接核对 516 项，问题 105 项。此处统计的是台账判定。

〔观测〕旧版 `level_generator_oracle.py` 把移除 `sincos` 导入处理器写在 `assert` 里，Python `-O` 会跳过这一步，第一组定位就停在未处理的导入。移出后两种模式复算的 19 组布置及 4 组生成流程均与旧夹具相同。调试版建表检查按实际的 `V32` 类型分别识别两张表，测试中调换占位和已见的次序会报两处差异。

〔观测〕[G1 复算](../fixtures/v3_task_g1_holdout.tsv)收录的共址入口从 115 变为 116。新增项只有一个调用方 `0x467530`，直接调用与 GOT 调用合计跨多个类别的仍有 17 项。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
P=.reference/venv/bin/python
cargo build --release --locked --offline -p gw2-rebuild --no-default-features --features player-build
# 可追加 --previous 指定按同样参数编译的 795b8b1f 玩家库。
for mode in -B -BO; do
  "$P" "$mode" re/tools/level_generator_oracle.py --check
  "$P" "$mode" re/tools/path_grid_oracle.py --check --player "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
  "$P" "$mode" re/tools/v2_task_d12_calls.py --check
done
"$P" -BO re/tools/v3_task_g1_callgraph_bias.py --check
"$P" -BO re/tools/teamwork_review.py --check --baseline --list-new
```

## 244. 共享连接的存储与房间提供端退出

〔观测〕macOS 2.0.60 的 `RefCell<GraphwarClientConnectionHandler>` 析构在 Intel `0x775f4`、ARM `0x2b6b4` 取 `+0x38`，分别在 `0x775f8`、`0x2b6cc` 调到 `0xc2770`、`0xde100`。两个目标的具名类型均为 `Arc<Mutex<Option<TcpStream>>>::drop_slow`。扣除借用计数后，流句柄在连接对象 `+0x30`。转发时从这个句柄取 `Arc` 内 `+0x1c` 交给 `GraphwarStreamBuffer::write_event`。两架构各核九处调用，含房间端和远程事件回复，见[调用与释放检查](../tools/broker_stream_oracle.py)。`struct_audit2.tsv` 的 `GraphwarStreamBuffer<S>` 是旧轮次的复原端写法。

〔观测〕[连接探针](../tools/stream_lifetime_oracle.py)分别运行 Linux 原版和优化玩家库的 22 个客户端模块。原版从 `0x45a340` 建连，取出传给 `0x439e80` 的 48 字节捕获，执行 `0x438880`。线程创建、等待和系统读写由探针接管。输入为成功建连、编号 92 的 `NewConnection`、`Setup` 和暂时无数据。每次核对帧函数拿到的地址、锁、引用计数和调用次序。Linux 流落在 `Arc+0x18`。最后检查处理器引用确为一且无借用，模拟最后一次减计数，再走实际虚表析构。

| 结束方式 | 交付事件 | 状态变化与调用 | 读帧 / 写帧 | 上行字节 | 唯一一次关闭时的强引用 / 流锁 |
| --- | ---: | ---: | ---: | ---: | --- |
| 连续断开两次后释放 | 9 | 98 | 5 / 4 | 192 | 1 / 持有，随后写空 |
| 仍连接时释放 | 9 | 78 | 5 / 3 | 134 | 0 / 未持有 |

〔逐位〕两组上行帧与原版一致。〔观测〕`c5a67145` 的玩家库也通过同样的事件和调用序列对照，但它最后释放的类型多包一层 `GraphwarStreamBuffer<TcpStream>`。本轮连接直接保存流，帧函数按需借用。〔推断〕用无字段类型承载这两个函数，测试保留通用读写参数。原版的方法签名和其余连接是否曾有可消去的单字段包装仍未知。本实验没有调度真实线程。

〔观测〕Windows 2.0.60 目录请求两端与提供端客户端按连接 `+0x20` 找流，提供端服务侧按 `+0x30`。分别核对所经的 `0xe7860` 读帧或 `0xe7c40` 写帧。请求客户端连续停止两次，仅在锁内关闭一次。提供端服务侧读到 EOF，先移出连接，再关流，随后释放房间。Mac 能具名对上的目录请求客户端读写偏移为 `+0x30`，关闭时从 `Arc+0x50` 取描述符，其他三种角色未据此认定。

〔观测〕Windows `RoomServerRoomProvider::drop` 在 `0xe5bb6` 读数量，`0xe5bbf` 取数组首址，按 128 字节步长正序在 `0xe5bd7` 调 `GraphwarGameServer::stop`（`0x170070`）。分别建立 0、1、3 间房，实测每项恰好一次，退出该函数时目录连接仍开着。探针抑制开线程，`+88` 为空，原版仅经过 `0x17008b` 到 `0x170249` 的路径。复原端另用本地线程检查停止命令及连接释放顺序。改前单房只收到关闭，改后先收到停止。该回归不能证明原版有线程时的等待过程或字段自动析构全序。

〔观测〕旧帧探针把非 Linux 执行放在 `assert` 中，Python `-O` 会跳过。改后普通及优化模式均跑 Linux、Android、Windows 与 Mac 2.0.53、54、57、60 双架构共 11 份，每份 74 类往返、64 组读和 21 组写。逐个篡改另十份模拟输出都能检出。六个既有探针在两种模式下的输出均与改前普通模式逐字节相同，85 行帧夹具未变。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
P=.reference/venv/bin/python
cargo build --release --locked --offline -p gw2-rebuild --no-default-features --features player-build
# 可追加 --previous 指定以相同参数构建的 c5a67145 玩家库。
for mode in -B -BO; do
  "$P" "$mode" re/tools/stream_lifetime_oracle.py --check --player "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
  "$P" "$mode" re/tools/broker_stream_oracle.py --check
  "$P" "$mode" re/tools/stream_buffer_oracle.py --history --check
  "$P" "$mode" re/tools/test_stream_oracles.py
  for name in client_connection server_connection windows_broker windows_providers room_provider; do
    "$P" "$mode" "re/tools/${name}_oracle.py" --check
  done
done
cargo test --offline --test windows_broker_truth provider_drop_stops_rooms
```

## 245. 节点所在模块与障碍局部更新

〔观测〕§140 的配对能证明注册到了哪些回调。`f29cb481` 中有七个类在原版路径下多了一层 `node_class`，当时 48 个初始化入口和 24 个回调入口仍然都能配对。这七类是 `AxisDrawer`、`EffectDrawer`、`EntityDrawer`、`GraphwarAdSwitch`、`GraphwarFunctionInput`、`GraphwarPlane`、`PlayerShowcase`。Android、Windows 和 Mac 双架构保留了四个初始化器和方法、常量派发的模块名。例如 `GraphwarPlane` 的初始化器都在 `graphwarrust::graphwar_plane::_::__init`。Linux 原件已剥离符号，文件名和调用记录无法单独区分文件内部的模块。

〔观测〕复原端将七个声明连同对应实现移回原模块。[当前检查](../tools/gdext_symbols.py)要求每个类的四个初始化入口同在该层，覆盖全 12 类。将任意非空子集放回内层或让一个入口同时有额外的子模块名都会被拒绝。旧玩家库首先在 `AxisDrawer` 失败。〔未知〕这无法恢复原宏写法或字段可见性。旧版 [虚方法探针](../tools/gdext_virtuals.py)在 `-O` 下跳过 `setdefault` 与错误签名查询，六份映像各查询零次后误报夹具过期。现两种模式每份均查 12 类 × 2 个入口 × 31 个名称，另做等量错误签名对照。命中 42 个包装入口，注册表与虚方法表未变。

〔观测〕`ObstacleDrawer` 是内嵌的普通对象，原版名为 `obstacle_drawer::ObstacleDrawer`，复原端去掉了中间的 `live`。原版 `GraphwarPlane::process` 有两个调用点，具体走哪一个取决于父句柄。下表地址均为映像地址，Windows 含首选基址。调用次数由队列长度决定。

| 2.0.60 | `process` | 两处调用点 | `update` |
| --- | --- | --- | --- |
| Linux | `0x4b83f0` | `0x4b8649`、`0x4b867f` | `0x3ee190` |
| Android | `0x4be534` | `0x4be784`、`0x4be7b8` | `0x422590` |
| Windows | `0x1800c6c20` | `0x1800c6e98`、`0x1800c6ed2` | `0x180100400` |
| Mac Intel | `0x152840` | `0x152ac1`、`0x152aff` | `0xb2470` |
| Mac ARM | `0x12ea8c` | `0x12ecdc`、`0x12ed10` | `0xd10d8` |

〔观测〕Mac 的障碍回调在 `0x143c4e`、`0x121c0c` 分别调用 `RawVec<obstacle_drawer::ObstacleUpdateData>::grow_one`，都将对齐 4、大小 16 交给扩容函数。Windows `0x180048060` 也保留这个向量的名称。早期 `PixelRect` 称呼保留作测试别名。Linux 回调 `0x4be4f5` 写四个角点，第五项沿 `0x4be4df → [0x9bbdf0] → 0x460e50` 扩容。〔推断〕各角点字段采用现用描述名，原拼写未知。

〔观测〕[连续更新探针](../tools/obstacle_queue_oracle.py)在 Linux 原版依次加、毁交替七次。两种父句柄与两种镜像交叉，共四组。优化玩家库接收原版产生的矩形队列和掩码，执行两种镜像。均将队列元素本身的地址传下去，偏移从 0 到 96，步长 16。读完才清空长度，保留容量 8。已有精灵时，`0x3ee20b` 和 `0x3ee23c` 连读两次不同尺寸，先取第一次的中心、第二次的宽度，随后依次设位置与缩放。管理器共享借用期间，掩码强引用数从 1 增至 2，持锁建图和上传，解锁后减回 1，最后归还管理器借用。

〔逐位〕每组写入 441、400、1681、1681、1681、0、1 个透明度字节。逐次核对可写下标、实际写入和每次上传的 1,200,000 字节。重复区域不合并，空交集也上传。旧库的 14 份缓冲内容也相同，但传栈副本、读一次尺寸就设置位置、没有临时强引用，并一次借用整张可写切片。首次建图另走 256 字节掩码，先复制并解锁，再替换数组、追加 512 字节、建图和挂载精灵。〔未知〕Godot 对象、数组和上传接口由探针模拟，未据此推断 GPU 输出、锁争用或真实分配成本。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
P=.reference/venv/bin/python
cargo build --release --locked --offline -p gw2-rebuild --no-default-features --features player-build
SO="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
for mode in -B -BO; do
  "$P" "$mode" re/tools/test_gdext_registration.py
  "$P" "$mode" re/tools/gdext_registration.py --check --player "$SO"
  "$P" "$mode" re/tools/gdext_virtuals.py --check --player "$SO"
  # 可为队列检查追加 --previous，指定同参数构建的 f29cb481 玩家库。
  "$P" "$mode" re/tools/obstacle_queue_oracle.py --check --cross --player "$SO"
  for name in plane obstacle_drawer obstacle_lifetime; do
    "$P" "$mode" "re/tools/${name}_oracle.py" --check
  done
done
cargo test --offline --test plane_manager_truth --test plane_drawers_slice2_truth -- obstacle
```

〔逐位〕另在同一台 RTX 4060 Laptop、Vulkan Forward+ 上[实播六对回放](16-client.md#117-实播障碍破坏)，检查两处 48×48 区域。原版与复原端每次分别有 362 和 377 个像素变亮。载入与播放后分别比较，两块的 RGB 全同。〔观测〕结算画面仍有粒子和待机环差异，六对整屏均未过原门槛。

## 246. 输入框清空、信号连接与玩家改名

〔观测〕[输入回调探针](../tools/input_signal_lifetime.py)沿用[士兵选择](#170-输入框选择士兵和写入回合号的时机)，再区分取文结果。Linux 2.0.60 的 `process` 在 `0x4fd4a0`。本地真人开始编辑或旁观者选中士兵后，查不到函数时分别经 `0x4fdc36 → 0x4fdc6f`、`0x4fdbad → 0x4fdbe6` 直接写空串。已有函数时才比较文本，包括已存空串。下表限同步编辑框这一步，不含旁观路径随后为移动光标而重读的文本。

| 取文结果 | 读框 | 写框 | 此时请求重绘 |
| --- | ---: | ---: | ---: |
| 无函数，框内任意 | 0 | 1 | 0 |
| 有函数，文本相同 | 1 | 0 | 0 |
| 有函数，文本不同 | 1 | 1 | 1 |

〔观测〕之后两路都禁止编辑。本地真人立即重新允许编辑、取焦点、排队刷新。同一回合再次处理保留草稿。旁观者把光标移到末尾、排队刷新、请求重绘。`9318416c` 把无函数当作已存空串，空框时只读不写，非空时多读并提前重绘一次。原版与修订后的优化玩家库分别核对 14 个首次同步、7 个同回合草稿、4 次标签更新、3 帧节点缓存和 6 帧图标检查。

- 〔观测〕`process` 在 `0x4fd5df..0x4fd60f` 取根绑定、克隆后端并释放根绑定，随后才查管理器。`force_update_cb` 在 `0x4f257a` 再读一次文本，有标签和士兵才在 `0x4f264e..0x4f267e` 取后端。写标签时后端与位置模块各多一个强引用、一个共享借用，队伍模块只多一个强引用，最后更新字号前均归还。缺根时两入口分别在原源码第 521、327 行解包失败。独立节点自测保留缺根处理。
- 〔观测〕模式改变时另取纹理加载器。`0x4fe3c5` 写图标，`0x4fe3ef` 释放临时纹理，`0x4fe420` 归还加载器借用，`0x4fe429` 才记下新模式。两次普通、一次微分、再一次普通，第二帧未重取纹理。最后两帧先清空纹理表并切至微分，再恢复纹理表但不换模式。`0x4fe358` 未命中也写模式缓存，恢复表后没有补设图标。
- 〔观测〕`ready`（`0x4fd1b0`）连接窗口尺寸变化、更新字号、连接文字变化与提交。将三次连接都设为失败，仍全部执行。三个 Callable 在 `0x4fd3d0 / 0x4fd3ec / 0x4fd408` 依次释放提交、文字和尺寸回调。单独令 Window 缺失，首个 Callable 构造后在原源码第 508 行解包失败。两端均检查到错误入口，未执行展开。
- 〔逐位〕[字号对照](../tools/input_size_peer.py)核对 Linux `0x4f1a50`、Android `0x44a540` 和复原端玩家库的 60 组整数参数，含 UTF-8、边界宽度与超长输入。〔观测〕Windows 与两份 Mac 切片只核对调用关系。Linux `ready` 调一次，`force_update_cb` 有两处调用，另有两处尺寸变化回调。退格两个方向各五个调用点，分别覆盖实参 1–5。

〔观测〕[玩家外观探针](../tools/showcase_lifetime.py)中，`PlayerShowcase::ready` 四次取得基类句柄，依次给根查询、两次输入框查找和 Callable。改名 `0x4efe80 → 0x8bc7a0` 取得 GString 所有权，在 `0x8bc7cf` 释放，`0x4efeb5` 保存，`0x4efeba` 增加变更计数。旧库直到计数增加后才释放字符串。空名、Unicode 名和重复名的保存参数相同。原版与修订库各复跑 2 次初始化、3 次改名、14 次更新、38 次绘制和 4 次离树错误。〔逐位〕八种图层组合各取四种大小，核对目标矩形、调制色和两个布尔量。〔未知〕探针替代 Godot 对象、引擎接口与保存入口，未据此判断真实重入、闪烁、丢焦点或存盘失败。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
P=.reference/venv/bin/python
cargo build --release --locked --offline -p gw2-rebuild --no-default-features --features player-build
SO="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
for mode in -B -BO; do
  for name in input_signal_lifetime input_size_peer showcase_lifetime; do
    "$P" "$mode" "re/tools/$name.py" --check --player "$SO"
  done
done
# 生命周期两项可额外加 --previous 指向按同一参数构建的 9318416c 玩家库。
for name in function_input_oracle input_delivery_oracle function_button_oracle player_showcase_oracle; do
  "$P" -B "re/tools/$name.py" --check
done
cargo test --offline --test plane_drawers_slice2_truth function_input_missing_formula
```

## 247. 项目行号与输入框字号入口

〔观测〕[项目行号检查](../tools/denom_locations.py)用 2.0.60 Android 的 1,244 个地址复算两列行号。旧规则排除了编译器和包缓存目录，仍会收进 `target/…/build/godot-ffi-…/out/` 下的文件。现行判据只计 `src/<扁平模块>.rs`，保留其余键到 `other_loc`。每个地址内按路径与行号去重。按 §531 修正取址后，两种判据分别计得 2,045 和 2,043 项。两处生成文件引用均核对了指令、重定位、路径字节、长度、行列号。

| Android 入口 | Location → 路径地址 | 生成文件与行列号 | 本组尚有项目键 |
|---|---|---|---|
| `0x422590` ObstacleDrawer::update | `0x853bf0 → 0x17c584` | `table_scene_classes.rs:28:36` | 有 |
| `0x44a540` GraphwarFunctionInput::update_sizes | `0x8553d0 → 0x17c584` | `table_scene_classes.rs:28:36` | 无 |

〔观测〕`d8240db1` 及以前的 2,051 → 2,048 读数含误算的引用。`0x8aad30` 的确记录 `gdextension_interface.rs:1324:115`，但 `EntityDrawer::process` 内 `0x4bbe08` 未引用它，撤回原表第三行。另四个入口 `0x3dca1c`、`0x3f0644`、`0x42641c`、`0x44ded0` 合计删除五个缺少对应取址的项目键。五行的裁决和源码组均未改变。

〔观测〕合并单态化实例并把闭包归入父方法后，434 组中有项目行号的从 302 变成 301，没有的从 132 变成 133。对应业务入口从 365 / 194 变成 364 / 195。另 13 条形态为 `business` 的 serde 派生代码仍排除。模块表沿用 `lin_fns_noloc` 列名，实际统计 Android 源码组。Linux 项目行号的主文件与行数仍有 527/527 与边界台账相同。旧版数字见 §56 等当时记录。

〔观测〕另外核对 Linux [输入框字号代码](../tools/input_size_peer.py)。`0x4f1a50..0x4f2005` 是独立 FDE。直接调用位于 `0x4236c5`、`0x42c08a`、`0x4f2481`、`0x4f2ad0`、`0x4fd2ae`。此前仅凭绑定库的生成文件路径将其归为 `loc-gdext`，现在按入口执行证据单列为 `entry:no-loc`。相对 `994e50ea`，Linux 全表只有这一个起点改变分类。`implemented` 合计由 558 变为 559，F1 仍为 426。此入口与 Android 的同名组重叠。

〔观测〕用 `994e50ea` 与本次入口分别重放 47 项检查。原有样本的命令和输出保留在该提交。下列四份表由现行入口派生，其余复核没有表格差异。

- [C5](../fixtures/c5_missing_fde_preaudit.tsv) 的 `0x5014e0`、[v2 Task H](../fixtures/v2_task_h_missing_fdes.tsv) 的 `0x4dc720` 各有一条调用方列表变动。新增 `update_sizes` 排进定长列表，分类未变。Task H 的 G 集合只多 `0x4f1a50`，553 → 554。复核时按地址升序，将每项编码为小端 `u64`，校验整个序列的 SHA-256。
- [G1](../fixtures/v3_task_g1_holdout.tsv) 的四轮级联各增加一个已知入口，未注入的分母 11,278 → 11,277，四轮改变分类的计数仍为 81、166、494、1,243。
- [G2](../fixtures/v3_task_g2_match_bench.tsv) 两端各不超过 1,500 字节的跨架构样本 117 → 118 对。偏移集合的平均 Jaccard 相似度 0.566 → 0.563，立即数集合 0.360 → 0.359。这些均值仅适用于该样本。

〔逐位〕沿用 §246 的 60 组输入，Android、Linux 原版与优化玩家库交给控件的字号 `i32` 相同。〔未知〕这项证据没有比较字体实际光栅化，也不能把所有仅含绑定库行号的入口都归为游戏代码。

```bash
P=.reference/venv/bin/python
"$P" -BO re/tools/denom_locations.py --check
"$P" -B re/tools/global_triage.py --denom-outside --check-ledger
"$P" -B re/tools/global_triage.py --check-entries
for probe in unknown_c_edge v2_task_h_missing_fdes v3_task_g1_callgraph_bias v3_task_g2_disasm_match; do
  "$P" -BO "re/tools/$probe.py" --check
done
"$P" -B re/tools/macos_history.py --check
"$P" -B re/tools/input_size_peer.py --check --player "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
python3 re/tools/function_coverage.py --stats
python3 re/tools/check_status.py
```

## 248. 按钮订阅和准备页借用顺序

### 248.1 两个按钮管理器

〔观测〕[订阅检查](../tools/button_subscription.py)在 Linux 原版从根节点 `ready` 的 `0x3a3584` 进入。普通按钮从 `0x3aaca0` 前序查找，函数键盘从 `0x3f00b0` 查找。都从子节点开始，命中按钮后继续递归。下表按调用先后列出借用按钮、分配 8 字节闭包捕获和结束按钮借用的位置。macOS 和 Android 列只核对具名目标、顺序和分配实参。

| 平台 | 普通按钮 | 键盘按钮 |
|---|---|---|
| Linux | `0x3a3821 → 0x3a3873 → 0x3a38ca` | `0x3f03aa → 0x3f03f8 → 0x3f0457` |
| macOS Intel | `0x4c132 → 0x4c17b → 0x4c1d2` | `0x64092 → 0x640de → 0x64135` |
| macOS ARM | `0x4bb88 → 0x4bbb8 → 0x4bbfc` | `0x4cd40 → 0x4cd70 → 0x4cdb4` |
| Android | `0x39ae0c → 0x39ae3c → 0x39ae80` | `0x42475c → 0x42478c → 0x4247d0` |

〔观测〕在同一棵七节点合成树上改变三次类型匹配，分别得到 1、6、8 个订阅。管理器始终先增加一个强引用。`994e50ea` 先装箱再进 `bind_mut`，现把装箱移到借用内。普通按钮先订阅，键盘订阅追加。调用实际安装的 `FnMut`，普通通路转发 `fire`、`toggle_chat`、`exit_play` 和 `save_screenshot`，键盘在这四个输入中只转发 `fire`。执行捕获的析构后两个管理器各余一个强引用。此处替代了终端发送和引擎接口，通道失败路径另由 [button_channel_oracle.py](../tools/button_channel_oracle.py) 检查。

### 248.2 准备页

〔观测〕Linux `0x4b1640` 是 `GraphwarSetupControl` 的 `base_mut`。原有 [显隐探针](../tools/setup_visibility_oracle.py) 把该入口记为 `to_gd`。重新执行两组原版后只改事件名。四份原件的[调用点核对](../tools/setup_guard_paths.py)覆盖 7 个方法，每份命中 97 个所选调用点，含 12 个 `base_mut`。地址序列包含互斥分支和异常清理，不能当作执行次数。

[借用对照](../tools/setup_pair.py)在 Linux 原版和优化玩家库中执行实际的 `godot-cell` 保护与归还逻辑。模拟独占调用入口、Godot 方法、节点查找和后端订阅边界。读取不可访问计数、临时值和捕获。三类输入共 76 组。`994e50ea` 各组都至少有一个事件不同，修订库各组的所测事件均与原版相同。

- 〔观测〕显隐回调从 `0x4c4bab` 借用基类，`0x4c4be6` 对对象延迟调用 `force_title_update`，参数为空。`0x4c4bf0` 经槽 `0x9ba720` 释放返回的 Variant，`0x4c4bf9` 才归还借用。旧库通过 Callable 延迟调用，派发时不可访问计数为 0，原版为 1。
- 〔观测〕5 组命中根节点，6 组缺根。除 `ready` 外，基类借用跨过查根与 `unwrap`，命中时在绑定根之前归还。`force_title_update` 执行到返回，另四条命中路径止于首次根绑定。缺根止于 panic 入口。`process` 后续两队容器、玩家列表和 IP 标签的查找另按静态调用点核对。
- 〔观测〕`ready` 首次借用只跨过基类克隆。两输入框与两聊天按钮各自有无，另五个按钮一并有无，搭配连接全成功或全失败，共 64 组。`0x4cf8b0 / 0x4cf92d / 0x4d0977` 均先构造 Callable。缺输入框时跳过连接，仍保留临时值。聊天按钮各自在判断有无之前克隆控制器。第二次后端订阅单独克隆纹理加载器。两个聊天按钮都存在时该处强引用数为 5，都缺时为 3。最后在 `0x4d0d0c / 0x4d0d2f / 0x4d0d52` 按提交、显隐、文本改变的顺序释放 Callable。

〔观测〕macOS x86_64 和 arm64 的 `ready` 都有 8 个直接闭包。序号 5 和 7 的入口分别是 `0x138300 / 0x138b70` 和 `0x1157b0 / 0x115f08`。[聊天探针](../tools/setup_chat_scene.py) 在调试库先检查各序号恰好对应一个独立地址，再跟踪点击和消息。对照构建在两次信号连接处使用 `Option::map`，闭包增至 10 个，按旧序号采集会漏掉两类事件，即使界面记录相同。序号只用于定位，行为仍看 Linux 事件序列。

〔未知〕这些借用或分配差异能否单独引起玩家可见故障。缺节点与连接失败来自合成输入。以下命令使用 §246 的构建方式，可另加 `--previous` 指向 `994e50ea` 同参数优化库。

```bash
P=.reference/venv/bin/python
SO="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
for opt in -B -BO; do
  "$P" "$opt" re/tools/button_subscription.py --check --player "$SO"
  "$P" "$opt" re/tools/setup_pair.py --check --player "$SO"
  "$P" "$opt" re/tools/setup_guard_paths.py --check --trace
  "$P" "$opt" re/tools/setup_visibility_oracle.py --check
done
```

## 249. 屏幕表与战役选关弹窗

### 249.1 收集和切换

〔观测〕[屏幕探针](../tools/screen_lifetime.py)从 Linux 原版 `0x3a3b2f` 的父节点查找成功处运行到 `0x3a3d87`。`ScreensControl` 用 `Control` 取出。`0x3a3b6b` 仅枚举直接、非内部子节点。`0x3a3c34` 检查克隆的 `Node`，`0x3a3c5c → 0x447ab0` 尝试转成 `CanvasItem`。成功时从原节点取名，`0x3a3d2a` 插入表后才在 `0x3a3d4d` 释放 `StringName`。macOS 双架构的[具名调用](../tools/campaign_names.py)区分了 `Gd<CanvasItem>` 和 `Gd<Control>` 两种值类型的表。

〔观测〕重用同一张表不会先清空，重复的名字保留最后一个可转换的节点。回收的 15 个子场景根都是 `Control`。合成样本中 `MainMenu` 的最后一个同名节点为 `Node2D`，原版选 #27，`994e50ea` 对照库选前一个 `Control` #26。随后仅传两个子节点，表长分别为 7、1。最后传空数组，表长分别为 7、0。

〔观测〕`0x3af700` 按键显示弹窗，`0x3af850` 按哈希槽顺序切屏。广告容器存在时，离开可见的 `PlayScreen` 在 `0x3afa1e` 延后调用 `create_ad_view`，进入隐藏的 `PlayScreen` 在 `0x3afad5` 延后调用 `destroy_ad_view`。两路都先释放返回值再设可见性。确认购买 `0x3aff82` 也直接延后调用后者。旧库额外查询方法是否存在，合成缺方法样本因此少派发。桌面占位脚本和回收的脚本均有这两种方法。

〔观测〕两组哈希种子覆盖 10 次收集、150 次弹窗和 420 次切屏。修订玩家库的表内容和所测事件顺序与原版一致。模拟了 Godot 子数组、类型归属、名称和调用返回，未观测真实广告或购买服务。

### 249.2 先填充再显示

〔观测〕[分发探针](../tools/campaign_dispatch.py)从原版 `0x3b0830` 和玩家库 `GraphwarRootNode::process_button_pressed` 进入。`0x3b0dc7..0x3b0dd5` 将完整命令存入根对象，`0x3b0dfd` 查 `JoinLevelPopUp`，命中才在 `0x3b0ec6` 查关卡。`0x3b34cc` 起再查一次弹窗，命中则在 `0x3b35b5` 显示。空表省去散列。`level_99` 命中弹窗但查不到关卡时仍显示弹窗，未改标题、说明或模式。

〔观测〕21 个实际键和 7 个异常键分别配三种屏幕表、两种关卡表，共 168 组。两端都查弹窗 224 次、查关卡 56 次、显示 56 次。另 6 组在两次查询间换表，仅第二次命中新表的 2 组显示。比较了命令分配、上一键释放、根字段内容及控件操作。本节对照时复原端仍通过 `RootControlState` 传递命令状态（§348 已改），核对只覆盖查表、显示和返回时的根字段，未证明其间每条指令的存放位置相同。

〔观测〕[填充探针](../tools/campaign_join.py)比较原版命令分支和玩家库对应方法。两端用真实关卡表，替代 Godot 控件和贴图边界。标题、说明、坐标轴、函数、轮次、时间各转换和查找一次。逐个移除控件，原版在 `src/graphwar_root_node.rs` 的 824、827、830、835、840、845 行进入 `unwrap_failed`。玩家库在同一查找处停止，未比较展开后的行为或源码行号。每个图标从取引用、设图到解引用，加载器的只读借用计数始终为 1。优化器固定说明框名字时，探针核对长度和两段常量。保留名字参数时逐次核对 `LevelDescriptionEdit` 的长度与内容。

| 条件 | 时间按钮操作 |
|---|---|
| 有回合上限 | `0x3b2974` 构造空值，`0x3b299a` 动态调用 `set_button_icon`，`0x3b29a7 / 0x3b29b5` 依次释放结果和参数，再写十进制文字 |
| 无上限，贴图存在 | `0x3b304b` 设置图标，`0x3b306e` 写空串 |
| 无上限，贴图缺失 | 不设图标，也不写文字 |

〔观测〕每关各跑资源齐全、四种单表为空共 105 组，另 84 组用非空表排除目标模式。修订库和原版在所测事件上一致。`9318416c` 对照库在缺时间图的 10 关多写一次空串。缺图时依次预览 1 和 0，再恢复贴图预览 0，原版文字操作为写 `5`、不写、写空串。另将动态清图改成类型化 `None` 的对照构建不能通过事件检查。〔未知〕常规安装中会否出现缺图、缺控件或中途换表。

按 §246 构建 Linux 玩家库。`screen_lifetime.py` 可加 `--previous` 指定旧屏幕实现。`campaign_join.py` 的旧对照绑定固定镜像指纹，未重建的同提交库未必相同。

```bash
P=.reference/venv/bin/python
SO="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
for opt in -B -BO; do
  "$P" "$opt" re/tools/campaign_names.py --check
  for t in screen_lifetime campaign_join campaign_dispatch; do
    "$P" "$opt" "re/tools/$t.py" --check --player "$SO"
  done
done
```

## 250. 生命管理器三张表的计数归属

〔观测〕同一段 `GraphwarLifeManager` 初始化代码，在 `f29ee73e` 的 Linux 优化玩家库有三条各加 1 的写入，修改屏幕代码后编译的对照库为一条加 2、一条加 1。按写入地址逐条编号，`p1_mid` 服务器第 75、76 项会分别误报为第 0、1 张表。原版三个写入点为 `0x523e3e / 0x523e98 / 0x52400d`，位于 `0x523de0` 的 `Rc::new_cyclic_in`。

〔逐位〕[离线检查](../tools/hashmap_order_life.py)在同一组人工线程初值下执行三个构造函数实例。直接读取 `Rc` 分配起点加 `0x28` 指向的 `Arc` 中 `+0x38 / +0x68` 和 `Rc+0x50` 三处，每处比较 16 字节。初值为 `0x1234` 时，存活、死亡时刻、延迟死亡依次得到 `0x1234 / 0x1235 / 0x1236`，线程计数变成 `0x1237`。初值 0、`u64::MAX-1`、`u64::MAX` 三组也逐字节相同。线程本地存储和分配器由探针提供，事件队列只传递一个句柄。

〔观测〕[玩家库编号](../tools/hashmap_order_analysis.py)在每个函数内按静态地址累加各写入点的增量，再加单条指令内部序号。测试覆盖 `1+1+1`、`1+2`、`2+1`、`3`。将 `2+1` 两次写入的执行顺序颠倒仍得到 `2,0,1`，不会按到达顺序重新编号。该规则用于已有构造路径。〔未知〕若其他编译器把初始化改写成互斥的代码块，需按实测字段复核站点映射。没有改动原版顺序或场景真值。

```bash
P=.reference/venv/bin/python
"$P" -BO re/tools/hashmap_order_life.py --check --player "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
PYTHONPATH=re/tools "$P" -BO -m unittest test_hashmap_order_scene
"$P" -B re/tools/hashmap_order_scene.py --client "$PLAYER_CLIENT" --strict-main --all --check
```

可重复传 `--player` 对比不同构建。最后一项在只有回环接口的网络命名空间运行，`PLAYER_CLIENT` 为独立的玩家版项目目录。

## 251. 战役控制器与退出时的关卡键

### 251.1 从文件读入到刷新按钮

〔观测〕Linux `0x417ef0` 按长度 1 的字符串 `"_"` 分隔，`0x417f45` 收集向量。§249 的[双架构符号检查](../tools/campaign_names.py)在 macOS `0x34c9c → 0xe2fc0` 和 `0x14b3fc → 0xa267c` 均指向 `Vec<&str>` 从 `Split<&str>` 收集。普通输入先分配 64 字节，对齐 8。9 段输入还增长到 128、256 字节。`0x418820` 逐个拼按钮名，先分配 6 字节的 `level_` 与数字，再把前者扩到 12 字节。释放数字后才查找 `Button`。缺少第 6 个按钮时，原件抵达本模块第 94 行的取值失败分支。

〔观测〕读档和覆盖时的顺序不同。[控制器](../../src/graphwar_campaign_control.rs)直接持有根节点，打开和写入使用 `&str`。模拟文件及节点另置于[测试支架](../scaffold/campaign_control_harness.rs)。

| Linux 入口 | 所测操作顺序 |
|---|---|
| `get_current_level` `0x418170` | `0x4181c5` 取 `GString`，转 Rust 字符串、解析、释放字符串与 `GString` 后，`0x418291` 关文件，再释放文件引用 |
| `save_current_level` `0x4183b0` | `0x418416` 取旧 `GString`，`0x41846d` 关文件、释放引用，`0x418526` 才转 Rust 字符串，`0x418554/63` 先解析新值再解析旧值 |
| 写入分支 | 旧值有效且不应覆盖时提前返回。否则尝试写入。即使写打开失败，`0x4186c8` 仍重解析新值，解析成功按 `wrapping_add(1)` 刷新 |

〔逐位〕[文件与按钮探针](../tools/campaign_lifetime.py)取已有的 39 组解析、12 组读档、7 组显隐、22 组存档。另加 8 组，含保留另一引用、写打开失败、空文本、最大值回绕、缺按钮。`9318416c` 的对照库（SHA-256 起始 `ae2dea60`）在 88 组返回和文件、按钮操作上均吻合，加入分配及释放后 87 组不同。新玩家库 88 组所测事件及数值均相同。缺按钮比较失败类别和失败前的调用，源码行号只对原版检查。五种删改或交换事件的负对照均被拒绝。〔推断〕`split("_").collect::<Vec<_>>()` 和 `String::from("level_") + &i.to_string()` 能解释分配轨迹，不能唯一确定原句。

### 251.2 谁持有关卡键

〔观测〕主动退出 `0x3b385f` 与自动返回 `0x3a7cd3` 都把根对象交给 `0x3afcf0`。有选关键、前态为 `EndingGame`、有客户端、胜方为 `Team1` 且战役控制器存在时，`0x3afdde` 的第二实参直接指向根 `+0xb0` 的字符串。此时状态模块的额外强引用和后端共享借用都已释放，战役控制器为独占借用。旧版进入命令分派或状态转换前把字段移到临时结构，保存时传入缓冲区指针与长度。新实现保留原字段，直到主动退出的清理阶段再写空。

〔观测〕[双端探针](../tools/campaign_root.py)对两条路径各取 8 个前态字节、4 个胜方字节和空槽、ASCII、带汉字的键，共 192 组。主动退出进入检查 96 次，回到 Setup 时排除 12 组前态已相同的输入，进入 84 次。两条路径各有 2 次传入进度保存入口。自动返回仅当前态为 `EndingGame` 时分两次独占借用依次停止客户端和服务端，释放借用后显示 Campaign，保留键，最后写回 `Setup`。合成输入覆盖分支，不表示所有组合都能在对局里出现。

〔观测〕玩家库两次编译分配给根节点和前态的寄存器分别为 `rbp / ebx` 和 `rbx / r14d`。探针从状态写回指令取基址，核对同一偏移的字节读取、比较两端和相等时跳过写回的落点。两版均复跑上述 192 组。

〔观测〕两端匹配的是借用变化、关卡键位置、保存实参与事件顺序。原版 `0x3afd0a` 先读键再读前态，返回后 `0x3a7cd8` 重读前态。所测优化库先比较前态，自动返回时复用了先前的值。未把这些加载指令标为逐位。探针截停于进度保存、回放写入、切屏、停客户端等边界。自动返回直接注入当前状态，单独在 §251.1 核对实际战役控制器。

### 251.3 五种模式的退出顺序

〔观测〕[原件探针](../tools/exit_play_oracle.py)运行 `exit_play`。`0x3b2cc9` 初读模式。联机分支先以两个独占借用启动 LAN 和 Broker。五条路径在 `0x3b3f2b` 切屏，`0x3b3f43..0x3b4045` 持有同一个后端独占借用。

1. 有客户端才在 `0x3b3f57` 重读模式。仅战役和联机查录制器，`0x3b3f96` 保存回放。同一后端的回放播放槽不参与此判定。没有据此确认混合槽位在正常对局中可达。
2. 释放录制器借用和额外强引用。音频控制器存在时 `0x3b3fdf` 解除隐藏静音。`0x3b4014` 按需释放关卡键，`0x3b401a` 写空。随后停止客户端、服务端，`0x3b403d` 清理视频写入器，最后释放后端借用。
3. 原件覆盖 960 组槽位组合，另测 50 组切屏时改模式、5 组停止时已清服、192 组保存条件、7 组借用冲突或缺模块、8 组不取录制器。插桩替代外部服务、磁盘、编解码器与真实线程。视频槽执行到析构边界，未实际导出视频。
4. [双端命令探针](../tools/campaign_commands.py)复核 8 处模式写入，均在显示目标界面之前。第一版候选在 `player_settings` 先显示后写入，触发负对照。再比较 5 个原模式 × 5 个切屏时注入的模式 × 客户端、音频、播放槽各有无，共 200 组。两端目标界面、保存选择、清键及停止顺序一致。网络与设置节点的引擎调用使用替身。普通玩家构建未启用视频功能，保留 §19.1 退出时的待算任务取消保护。

复跑需原件和未剥离符号的 Linux 玩家库。`--trace` 可单独加到原件退出、文件或双端根节点探针。保留旧对照库时，文件探针另接 `--previous` 并核对完整指纹。

```bash
P=.reference/venv/bin/python
cargo build --offline --locked --release -p gw2-rebuild --no-default-features --features player-build
L="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
"$P" -BO re/tools/exit_play_oracle.py --check
for t in campaign_lifetime campaign_root campaign_commands campaign_dispatch; do
  "$P" -BO "re/tools/$t.py" --check --player "$L"
done
```

## 252. 待机环第三段弧与第三个箭头

〔观测〕Linux 2.0.60 `EntityDrawer::draw` 在 `0x4b2e10` 读取一次小数时刻，`0x4b2e9d` 求 `A = tick / 120`。`0x19f9e8` 存 `d = 0x4000c152382d7365`，`0x19fbf8` 存 `2d = 0x4010c152382d7365`。`0x4b2eb1..0x4b2ebe` 连加两次，`0x4b372f` 从 `[rsp+0x198]` 取第三弧中心，加减半张角后再收窄到 f32。`0x4b2ecb..0x4b2ee0` 单独计算 `A+2d`，`0x4b3108` 从 `[rsp+0x180]` 取第三箭头角度。此前模块表已区分两个栈槽，旧实现仍让弧与箭头共用了后者。合拢计时表的更新条件见 §182。

〔观测〕`0x4b9a70` 构造顶点、颜色数组，各压入三次。`0x4b9c87` 取得可变基类守卫，`0x4b9cc4..0x4b9cf4` 逐个转换并释放数组，`0x4b9d4f → 0x3a01a0` 通过两个 `Variant` 调 `draw_polygon`。`0x4b9d5c..0x4b9d9c` 依次释放返回值、实参和守卫。原版 `sincos` 入参顺序为中心、正偏、负偏，本机优化玩家库为负偏、正偏、中心。逐枚比较角度位型集合和最终顶点顺序，未要求编译器按相同顺序调数学库。

〔逐位〕[双端机器码](../tools/ring_draw_lifetime.py)向各自 22 个管理器组成的客户端注入合成事件。两模式各取 26 组，分别走正常时钟和冻结时钟，共 104 次绘制。替换外部时钟源和 Godot 接口，保留小数时刻读取、计时表与绘制逻辑。两时钟返回给绘制函数的值相同。按士兵位置比较，456 段弧、306 个箭头的绘制参数、顶点和颜色一致。两端共用宿主数学库，未要求散列表遍历顺序一致。旧玩家库的第三弧结束角有 16 次相差一个 f32 刻度。下表时刻为整 tick 加余下的纳秒，合拢样本从 `3100 + 1 ns` 起计。

| 时刻 | 状态 | 原版和修正后 | 旧库 |
| --- | --- | --- | --- |
| 3214 + 3537586 ns | 已合拢 | `0x42003068` | `0x42003067` |
| 124241 + 2118198 ns | 待发 | `0x448201c4` | `0x448201c3` |
| 492881 + 3705112 ns | 待发 | `0x45808072` | `0x45808073` |

〔逐位〕[引擎采集](../tools/ring_pixels.py)只在 `EntityDrawer::draw` 读取时钟期间代入上述时刻。Linux、Godot 4.7.2、Vulkan Forward+、RTX 4060 Laptop、4× MSAA、1920×1160。每组都依次显示、隐藏、恢复绘制节点本身，保留子节点。棋盘以节点实测矩形 `[300,1579) × [196,962)` 裁切，按 RGBA8 比较。两种模式共 18 对裁切图相同。按表格顺序，开关该层在同时回合改变 3283、1814、1808 个像素，顺序回合改变 1261、774、767 个像素。每个模式的三张隐藏图完全相同。整屏单独统计，本次有一对隐藏帧在底部输入框 `[1002,1005) × [1066,1156)` 差 270 个像素，其余 17 对整屏相同。

〔观测〕同时回合 `124241 + 2118198 ns` 再分四组。旧实现与只改数组和调用方式的版本在显示和恢复时均只差 `(1072,530)` 一个像素，原版 `9dbcf6ff`，两者均为 `6d9af2ff`。隐藏时差异消失。只改弧角和两处都改的版本三帧均相同。〔未知〕未测自然对局落入这些时刻的概率，也不能据此解释 [客户端记录 §117](16-client.md#117-实播障碍破坏) 的整屏差异。

复跑时用同一个未剥离符号的优化玩家库和已导入的工程。可给机器码脚本加 `--previous 旧库路径` 核对修正前的位型。引擎采集需独立回环网络、Xvfb 和支持 Forward+ 的 Vulkan 设备，保留 Python 断言。加 `--witness-only` 只测上述单像素反例，旧版应在显示阶段报差。

```bash
P=.reference/venv/bin/python
"$P" -BO re/tools/ring_draw_lifetime.py --check --player client/libgw2_rebuild.so
"$P" -B re/tools/ring_pixels.py --check --client client
```

## 253. 回放容器、建行与重读

〔观测〕Linux 2.0.60 的列表处理入口是 ELF 虚拟地址 `0x4c6f40`，见[函数台账](../fixtures/function_coverage.tsv)和 §32。旧版 [界面审计](../fixtures/source_audit_client.tsv) 把它写成了 `0x3c6f40`，重复减了 Ghidra 基址。旧表保留当时的迁移规划。

〔观测〕[macOS 两架构的直接调用](../tools/replay_names.py)均指向 `Rc<RefCell<GraphwarReplayScreenControl>>` 的循环构造器、对 `VBoxContainer` 的递归查找、`instantiate_as::<Control>` 和以 `String` 为键、`Gd<Control>` 为值的散列表。Linux 控制器的根、容器、表依次在 `+128/+144/+80`。旧复原端把根与行都写成 `Gd<Node>`，同样能通过 160 字节大小检查。现用三个具体类型，离线行模型另见[测试宿主](../scaffold/replay_control_harness.rs)。

〔观测〕[五种树形](../tools/replay_owner.py)执行 `0x4c6b40`。先建通道，`0x4c6c50 → 0x523410` 内两次检查根句柄，再由 `0x523566 → 0x3ab990` 递归查找。首个同名节点类型错误时继续向下或转同级。旧版预查首个名字再转换，会漏掉这两个样本的后续匹配。完全缺失和同名全错时原版到 `0x925410`，位置 `65:107`。玩家库逐项比较访问顺序、类型转换和通道构造。仅开发用的局部场景允许跳过缺失的容器。

〔观测〕[单帧与刷新](../tools/replay_row_lifetime.py)在两端执行根调度片段。`0x3a6ad3..0x3a6b14` 期间控制器独占、纹理加载器共享，借用字分别为 −1 和 1。空帧也一样。定时按钮有无预填文字与有无回合限制交叉取四组，另依次让八处子节点查找失败。本轮两端的 12 组共 382 项观察一致。§254 又加入读文件前的两次复制。Godot 接口使用替身，原版读取合成压缩文件，玩家库在首次读入时注入对应的事件向量。

- `0x4c79d7..0x4c7ae3` 载入场景、实例化并加入树。`0x4c7b59` 查找播放按钮时通道仅有一个发送者。查找失败在 `100:76` 解包失败。
- `0x4c7bae..0x4c7bfa` 先复制文件名，再克隆发送端，随后借用按钮。`0x4c7ced` 归还借用，`0x4c7d71` 插入行。随后填写两个标签。先找各模式按钮再取图，时间按钮还会再查询一次。预填文字影响图标路径。
- `0x4c89f5 → 0x88d750` 才降低场景资源的引用计数。旧版在加入树前就降低了计数。刷新时 `0x4c6d34` 对仍在表中的旧行调用 `queue_free`，清表后才在 `0x4c6e59` 重扫目录。这里没有观测 Godot 最终销毁对象的时刻。

〔逐位〕[点击实验](../tools/replay_selection.py)把目录改为只列出无关文件，按钮仍用捕获的名字重开文件。两端均实跑解压、事件解析和通道。输入依次为原内容、同长度改名、替换成两条、合法空 gzip、坏 gzip、移走文件。读到的事件数为 `1/1/2/0/0/0`，核对类型、名字字节和 tick。六种输入分别走可复用和消费入口，接收端分别存活和已析构，共 24 组。接收端存在时，两端分别核对发送参数与队列槽的 24 字节向量头。关闭后原版另比对发送失败返回的向量头，玩家库核对析构地址与元素、缓冲释放。地址只在一次执行内比较。

〔观测〕Linux `0x4d9140` 转调 `0x4c69a0`，消费入口另减一个发送者。最后一个接收端析构后，`0x4c6a30..0x4c6a5c` 按 80 字节步长逐项释放未送达的事件，未发布队列块。回放按钮正常返回，普通命令按钮的发送失败处理不能套用到此处。实验直接调用两个入口，未断定界面会使用消费入口。目录与文件由替身提供，未覆盖真实并发改写。

〔观测〕[三个根命令](../tools/replay_setup_nodes.py)在 `0x3b2312/0x3b2c3a/0x3b2f06` 从树的根窗口查找准备页。进入与退出回放大厅在 `0x4c5e10` 分别禁用、启用聊天按钮，退出准备页调 `0x4c1ae0`。成功时取到节点后才归还根守卫，随后独占借用准备页。缺失时持根守卫到 `355:157/366:157/409:157` 的解包失败处。原版执行 47 组命令，24 组到切屏、11 组解包失败、6 组绑定失败、6 组借用失败。回放、对局或后端已借用的四组在查找前结束。其余 43 组与玩家库的聊天或清理处理方法核对访问、转换、借用和释放顺序。替换末端动作，未执行 panic 展开。

〔观测〕[引擎复测](../tools/replay_rows_scene.py)在调试和优化玩家库分别跑保留文件与替换文件两组，各取 21 个快照。玩家版按钮捕获 40 字节，对齐 8，保留列表的同一通道及文件名 `9`。调试版含诊断路径，捕获 104 字节。两版各记录 14 次尺寸或可见性信号，窗口从 64×64 恢复至 1600×900 后继续播放。

〔未知〕原始字段拼写与函数内联前的完整边界仍无法由大小和调用点确定。上述核对只覆盖所列接口。文件、压缩缓冲和解压器的相互存活期见 [§254](#254-读取回放时的名字文件与解压器)。

复跑需要带符号的 Linux 优化玩家库 `$L`，保留 Python 断言。`replay_names.py` 还需两架构 macOS 参考件。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/replay_names.py
for probe in replay_owner replay_row_lifetime replay_selection replay_setup_nodes
do
  "$P" -B "re/tools/$probe.py" --check --player "$L"
done
# 以下使用同版构建入口生成的完整工程。
"$P" -B re/tools/replay_rows_scene.py --check --client .gw2-build/client --check-narrow --player --release
```

## 254. 读取回放时的名字、文件与解压器

〔观测〕[建行实验](../tools/replay_row_lifetime.py)在 §253 的 12 组输入上加查两次独立复制，合计 406 项。Linux `0x4c701d/0x4c70c1` 从同一待处理文件名分别复制到行信息与读取参数，`0x4c70f2` 把后者交给读取器。`0x4c7bae/0x4c7d26` 分别为按钮和行表复制前一份。优化玩家库也核对三处缓冲互异，以及播放按钮与行键的复制来源。点击时另走 §253 的扫描、复制、重读顺序。

〔观测〕[文件实验](../tools/replay_reader_lifetime.py)直接执行 Linux `0x3d7950` 和 Android ARM64 `0x3da370`。优化玩家库从已安装的播放按钮回调进入读取器。合成目录和文件替换 Godot 接口，返回非空对象指针与实例编号。三端均以模式 1 尝试打开 `user://replays/123`，成功后读取上限 10,000,000 字节。Linux `0x3d79a0` 为目录前缀申请 15 字节，追加文件名后测试路径长 18、容量 30。改前的玩家库直接申请 18 字节。

| 文件状态 | 观察到的解析与清理 |
|---|---|
| 打开失败 | 只释放路径与传入的名字 |
| 零字节 | 进入解压，无非空压缩向量可释放 |
| 坏头、尾部截断 | 均未逐行解析，截断样本已有临时文本要释放 |
| 空 gzip | 对空行尝试一次反序列化，返回零项 |
| 含尾换行的一条记录 | 两次尝试，得到一条 `GameNameInfo` |

〔逐位〕有效输入核对 64 位事件标记、名字 `hello` 的字节和 `+72` 处的 32 位 tick 1。其余五组均为空向量。未将结构尾部四个填充字节计入 tick。

〔观测〕有效输入的操作顺序如下。表中地址为对应的调用点，Linux 的解码器一项列其两次分配释放。两端都先完成逐行解析。原版与修订后玩家库在六种输入的受测顺序一致。旧库在解压前已经对文件执行 `unreference` 并释放路径，解析前已经释放解码器。

| 操作 | Linux x86-64 | Android ARM64 |
|---|---|---|
| 打开、读取、释放临时 `PackedByteArray` | `0x3d7a3d/0x3d7a8e/0x3d7abe` | `0x3da404/0x3da440/0x3da45c` |
| 读文本、反序列化 | `0x3d8012/0x3d8229` | `0x3da4e4/0x3da714` |
| 释放文本 | `0x3d82aa` | `0x3da50c` |
| 释放解码器缓冲与状态 | `0x3d82d7/0x3d82ef` | `0x3da514` |
| 释放压缩向量、降低文件引用计数 | `0x3d8305/0x3d8342` | `0x3da528/0x3da548` |
| 释放路径、传入名称 | `0x3d83a8/0x3d83bf` | `0x3da594/0x3da5a8` |

〔观测〕[Mac 具名调用](../tools/replay_names.py)补充类型。Intel `0x921fc` 和 ARM64 `0xbad60` 指向 `FileAccess::open::<&String>`，两架构均有 `GzDecoder<&[u8]>` 析构。静态调用点包括异常清理路径，按地址排列不能说明执行顺序。

〔推断〕局部变量依次持有文件、压缩向量、解码器和文本，作用域结束时逆序析构，能解释观测。〔未知〕未断定原始变量名、写法、引擎销毁对象或操作系统关闭文件的时刻，也未观察到这六个样本因旧时序而改变返回的事件。

复跑时保留 Python 断言，使用未去符号的优化玩家库。`--previous` 可单测 `965f60a8` 的旧释放顺序。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/replay_reader_lifetime.py --check --player client/libgw2_rebuild.so
"$P" -B re/tools/replay_names.py
"$P" -B re/tools/replay_row_lifetime.py --check --player client/libgw2_rebuild.so
GW2_ORACLE_PYTHON="$PWD/$P" cargo test --offline -p gw2-re --test replay_reader_truth -- --nocapture
```

## 255. 结算保存与两轮灰烬特效

### 255.1 条数差和顺序差要分开查

〔观测〕复跑 §201 的组 4，固定两房服务端的散列表种子与随机流、第一房的搜索输入，客户端散列表种子随进程变化。每轮分别从准备页和结算弹窗退出，随后重建房间。用开发版做了两轮、带符号玩家版三轮，每次都另跑 Linux 2.0.60 原版。以下是这 10 对启动的历史样本，重复次数不作验收阈值。

| 样本 | 原版与复原端合计 | 同一对启动中存在差异 |
|---|---|---|
| 第一房原始条数 | 12 份 156 条、8 份 158 条 | 6/10 对 |
| 弹窗退出追加的文件 | 10 份空事件流，各 20 字节 gzip | 0/5 对 |
| 第二房原始条数 | 20 份 142 条 | 0/10 对 |
| 第一房归一后保留顺序 | 两种顺序 | 3/10 对 |
| 第二房归一后保留顺序 | 两种顺序 | 7/10 对 |

〔观测〕两名死者各只收到一次服务端确认。8 份较长的首房存盘都对 230 和 231 各多录了一条同 tick 的 `LifeInfo(false)`。§201.2 的受控投递也能使重复确认稍晚到达。比较器核对同一实体的首次死亡严格落在预定刻，随后至多另记一次，单列额外行的位置与时间。不会改写回放。

〔观测〕[存盘检查](../tools/bot_replay_order.py)先把每次运行自己的原始服务器通知包进 `EventInfo`，通过 Linux 原版读取器和记录器做一次数值解析与序列化。这样保留 `AddObstacle`、`PosInfo`、`EffectInfo`、`FunctionPoints` 等浮点字段的转换，不设浮点容差。按本组实际录制边界检查每一行事件载荷和先后关系。连接位置是本地 `Connecting`，跳过 `TickReply`、`RankInfo`、`BotAdded`，`LifeQueuedDeath` 用于校验死亡刻。第一房止于 `EndingGame`。`EndOfTurnInfo` 从线上 `Timer3m` 变为本地 `Timer1m`，截止刻原样保留，详见[回合计时](14-turn.md)。弹窗产生的空文件沿用 §201.3 单独校验。

〔观测〕跨进程比较再排除姓名、房名、连接编号、截止刻和外层录制 tick，将发射和特效时间改为相对激活刻。两房的剩余差异都在零基行 49–50、139–140。各处连续四条 `EntityEffectInfo(AshEffect)`，前两条顺序与服务端一致，后两条可能倒置。重同步期间另有分散的灰烬通知，这些仍逐条保序。

〔逐位〕只在四条连续、同 tick、前两条实体不同、后两条与前两条完整载荷集合相同的条件下，再计算一份按首对顺序排列第二对的摘要。每房要求正好两处。20 份第一房在此口径下 SHA-256 均以 `405bef10726e11dc` 开头，20 份第二房均以 `cbaa0cae251ce290` 开头。摘要只覆盖上述投影。检查器同时输出保序差异及两对 ID，原文件、死亡重复和外层时序的差别仍可见。

### 255.2 单独改变客户端的士兵表

〔观测〕[双端机器码实验](../tools/replay_ash_order.py)构造两个不接入网络的 Linux 客户端，各自实际执行 22 个模块的构造、下行处理、订阅和队列派发。原版 `0x3e2830` 处理服务端的实体特效，调用 `0x3d3530` 后返回 `0x3e2e32`。派发 `SkinGraphicsInfo` 时，`0x4741a0` 的 `bot_` 分支按所有者枚举士兵，另一次入队返回 `0x474318`。在 `0x3d3630` 弹出事件时读取实体 ID 和一字节效果值，忽略填充。

| 改动 | 属于 232 的桶遍历顺序 | 两端派发的灰烬实体 ID |
|---|---|---|
| 初始种子 `(1, 45678)`，同批处理 | 233、234 | 233、234、233、234 |
| 只将空士兵表的 `k0` 从 36 改为 41 | 234、233 | 233、234、234、233 |
| 初始种子改为 `(6, 45678)` | 234、233 | 233、234、234、233 |
| 从基准只颠倒两条服务端通知 | 233、234 | 234、233、233、234 |
| `k0=41`，先单独派发皮肤事件 | 234、233 | 234、233、233、234 |

〔观测〕另测只给 `bot_` 皮肤、不存在的所有者和普通皮肤，依次只有本地对、只有服务端对、只有服务端对。实验保留真正的线程局部 `RandomState` 访问器，只固定初始键。按早期客户端探针为多个访问器分别提供存储时，士兵表曾读到 `seed+33`。恢复同线程共享状态后两端均为 `seed+35`。这是构表计数，与实体 ID 无关。

〔推断〕本地再次写入灰烬、士兵表遍历顺序随客户端变化，可以解释双房样本中的换序。〔未知〕实跑未捕获每个客户端的具体键值，亦未将机器码实验中单批处理的结论外推到任意分包、任意皮肤或其他局面。

复跑沿用 §201 的分离存档和仅回环网络。去掉 `--ending-only` 可同时检查前三组。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/replay_ash_order.py --check --player .gw2-build/client/libgw2_rebuild.so
"$P" -B -m unittest discover -s re/tools -p 'test_bot*.py'
unshare --user --map-root-user --net bash -ec '
  ip link set lo up
  P=.reference/venv/bin/python
  "$P" -B re/tools/bot_opening_scene.py --check --ending-only
  "$P" -B re/tools/bot_opening_scene.py --check --ending-only --wire-only --client .gw2-build/client'
```

## 256. 大厅按钮订阅与房间行更新

### 256.1 构造和最后一个强引用

〔观测〕[构造探针](../tools/lobby_owner.py)执行 Linux 2.0.60 的 `0x3ef990` 和复原玩家库入口。先找 `ShowLocalButton`、`ShowGlobalButton`、`GraphwarLanVBox`，再循环构造控制器。逐个取走节点时，原版分别在 `src/graphwar_lobby_control.rs` 的 28:122、29:124、30:110 到达 `unwrap_failed`，未继续查找或分配控制器。`82e4ec4a` 三例都返回空。

〔观测〕两个按钮分别先独占绑定（`0x3efb86/0x3efc89`），再分配闭包（`0x3efbcb/0x3efcc9`），追加订阅后归还借用。旧库先装箱再绑定。macOS 两个架构有具名的 `GraphwarLobbyControl`、`Rc<RefCell<…>>` 循环构造、按钮和列表绑定。句柄布局与 §55 相符。复原端改用具体的 `Gd<Node>`、两个 `Gd<GraphwarButton>` 和 `Gd<GraphwarLanVBox>`。无引擎的模拟按钮留在测试支持代码中。

〔观测〕两种原始来源、两种回调表容量、三者的六种销毁排列，每个 Linux 库 24 次构造与销毁。控制器仍在时共 112 次点击，最后一个强引用消失后 32 次。后者均未触发按钮或列表操作。两个按钮的弱引用允许控制器值析构，最后一条弱引用释放后才归还 120 字节分配。〔推断〕构造器在正常路径直接返回 `Rc`。〔未知〕原始返回类型是否还有包装，凭必需节点缺失时的失败分支无法单独判定。

### 256.2 换页时每一行的归属

〔观测〕[列表切换](../tools/lobby_tabs.py)追踪原版 Linux、Android ARM64 与复原 Linux 玩家库。macOS 两个切片各自给出 `HashMap<SocketAddr, Gd<Control>>` 的具名 `retain` 或内联路径。来源变化时先改标志，再逐行复制句柄、请求 `queue_free`，调用返回后才移除行。Local 路径的两个动作在 Linux `0x44412e/0x44416c`，Android `0x423928/0x423958`。

〔观测〕每端 56 例、172 次释放请求，比较选中态、借用、表长、占用槽和删除标记。例中有两行时，两个释放入口分别看到 2 行、1 行。`82e4ec4a` 的 `drain` 让两次入口都看到 0 行，16 个非空换页样本均有差异。重复选择同一来源时不清空。

### 256.3 逐帧更新和缺失控件

〔观测〕[逐帧探针](../tools/vbox_update.py)执行 `0x4f90b0`。LAN 和 Global 各跑创建、复用、换键、处理器缺席、空目录清除、保持空目录六帧。每个 Linux 库对照 12 帧，原版与修订版各 464 个观察点一致，旧库 338 个。计数涵盖选定的引擎方法、通道发送者数、行数、后端和纹理加载器的强引用与借用变化。

〔观测〕模拟已排队的加入地址时，若玩家库内联了 `Sender::send`，探针先确认实际发送端为无界链表通道，再调用该通道的 `send` 并检查结果。两种编译方式均由房间列表自行取走队列中的地址。

- 先通过根节点取得后端。仅在所选处理器存在时另借根节点取纹理加载器，空目录也会取。处理器缺席时保留旧行。
- 新键用 `load::<PackedScene>` 和 `instantiate_as::<Control>`。加入子节点后先查加入按钮，再通过根节点取后端并绑定回调。降低场景引用后插表，第二次查同一按钮才设置禁用位。复用同键只做后一次查找，订阅数保持 1。
- 四个模式各自依次找按钮、借用加载器、取图、写图、放下纹理和借用。最后放下加载器再清理过期行。单独移除四种图片时，缺失项不写图，其他三个仍更新。
- 逐个移除必需控件，两个目录分支各八次。加入按钮的两次查找在原源码 90、110 行失败，两项文字在 113、116 行，四个模式按钮分别在 122、127、132、137 行。第一次失败时行尚未插入，另七次均已入表。
- 缺失根节点时，排队的加入地址先于可见性判断触发 `0x4fbe55`（167:141），可见列表的常规刷新触发 `0x4fbf7d`（172:137）。旧库均跳过。另核对行按钮的两种闭包入口。`0x4f027b` 调用发送后经 `0x4f0280` 直接返回，`0x50012b` 发送后立刻释放捕获值。两处均未解包发送结果。

〔未知〕引擎替身未执行整棵节点树的实际回收和异常展开，原始字段名、缓存行将来的复用顺序及可见影响未定。正常路径另在仅回环网络中用真实 Godot 运行 LAN、模拟目录、手动和列表加入。参见[客户端 §104](16-client.md#104-房间列表与加入时序)。

复跑按 §246 构建保留符号的 Linux 玩家库。三个机器码脚本都接受 `--previous`，可另传 `82e4ec4a` 的玩家库复验旧行为。

```bash
P=.reference/venv/bin/python
D=.gw2-build/client
for name in lobby_owner lobby_tabs vbox_update; do
  "$P" -B "re/tools/$name.py" --check --player "$D/libgw2_rebuild.so"
done
"$P" -B re/tools/lobby_tabs.py --check --mac
unshare --user --map-root-user --net bash -ec '
  ip link set lo up
  P=.reference/venv/bin/python
  D=.gw2-build/client
  "$P" -B re/tools/lan_output_scene.py --check --player --client "$D"
  "$P" -B re/tools/broker_scene.py --check --client "$D"
  "$P" -B re/tools/join_scene.py --check --client "$D"'
```

## 257. 播放器构造与音频资源释放

### 257.1 两种播放器的创建

〔观测〕Linux 2.0.60 的 `0x4bf090 / 0x4bf340 / 0x4bf480` 依次对应特效、士兵和实体移除回调。以士兵为例，`0x4bf36e` 检查父节点的 `clone`，`0x4bf382` 复制 MP3。`EffectAudioData::new` 在 `0x4bedc3` 再次检查父节点复制，之后才创建播放器、挂到父节点、指定音源、写增益并释放局部 MP3 引用。队列扩容检查在构造之后。Mac Intel 和 ARM64 分别在 `0xda000 / 0x99cd4` 保留 `Vec<EffectAudioData>::retain`，闭包来自 `GraphwarAudioControl::process_effect_audio`。

〔观测〕[队列探针](../tools/audio_oneshot.py)在 Linux 原件和复原玩家库各执行 38 步，含 16 次音效构造、9 次状态通知和 13 帧处理。引擎调用与扩容合计各 198 个观察点。`b835bbe0` 只有 164 个，16 个一次性播放器和 1 个轨迹播放器各少两次父节点复制。旧库的清理闭包在 `retain_mut` 内。若复原库内联 `set_stream`，探针在参数打包处核对方法槽、`AudioStreamPlayer` 类名、方法名、接收对象和音源。

〔逐位〕每步比较队列容量、顺序、每项的 16 字节模拟句柄、4 字节开始刻、1 字节启动标志以及增益位型，跳过尾部填充。旧库也符合这些字段。〔观测〕同帧先响的轨迹不会占用一次性队列的启动机会。暂停、双静音、回拨、启动后未播放和句柄失效样本见脚本。帧内时钟与锁见[§203](#203-音频帧的时钟和锁)。

〔观测〕[轨迹探针](../tools/audio_humm.py)记录 `0x4c0061 / 0x4c00c6` 两次父节点复制，中间 `0x4c0079` 把波形强计数加到 2。`0x4c00e7` 创建播放器，`0x4c01d8` 开始播放，`0x4c023c` 释放局部生成器，`0x4c0285` 插表。旧库开始播放时强计数仍是 1，局部生成器释放时表中已有新项。

### 257.2 销毁顺序与类型

〔观测〕Linux `0x3d1e48` 经槽 `0x9ba858` 到 `0x5268d0`。最后一个强引用销毁时，样本含一条轨迹和三个一次性播放器，其中最后一个句柄失效。复原库现与原件遵循同一次序。

| 顺序 | 原件和复原库的观察 | Linux 原件 |
|---|---|---|
| 1 | 自身弱计数 6 → 5，加载器强计数 8 → 7 | `0x5268d0` 起 |
| 2 | 销毁轨迹表，先对有效播放器调用 `queue_free`，PCM 强计数 2 → 1，再释放表 | `0x526923` |
| 3 | 依序检查队列三个句柄，仅前两项 `queue_free`，释放 384 字节向量缓冲 | `0x526928..0x52699e` |
| 4 | 五个 MP3 按装载顺序释放引用，PCM 强计数 1 → 0，释放样本和计数块 | `0x5269d0..0x526b83` |
| 5 | 隐含弱引用释放，弱计数 5 → 4 | 返回前 |

〔观测〕旧库先销毁队列，PCM 早于 MP3 释放。Mac 两架构各有 6 个包含 `graphwar_audio_control::FunctionAudioData` 的符号。两端均执行值和键值对两种析构，各测空实例号、已失效和有效三种情况。有效时先调用 `queue_free`，再减 PCM 引用。

〔推断〕按上述顺序平铺 `GraphwarAudioControl` 字段可以同时满足 216 字节发布版布局与析构次序。`FunctionAudioData::new` 用于表达插表前释放局部生成器的范围，尚无独立符号证明其方法名。〔未知〕原始字段名、引擎真正回收节点的时点及这些次序对听感的影响。

### 257.3 轨迹采样边界

〔逐位〕单轨 9 帧和三轨交叠 6 帧逐次核对士兵号、播放器、相位、开始刻、样本时差和双声道 PCM。使用[共享运行环境](../tools/audio_player.py)复制合成事件形成的堆，分别执行两份库自己的活动查询和处理方法。两端共用宿主 `expf`，播放器和缓冲区接口由记录桩替代。

| 模拟输入 | Linux 原件与复原库 | `b835bbe0` |
|---|---|---|
| 〔逐位〕水平线，初相位强制为 −1.25，首格相位为 −0.25 | `0x4c091b` 计算带符号余数，双声道各 `0xbfc00140` | 各 `0xbf000180` |
| 〔观测〕通过活动筛选后保留点列，取播放对象时清除激活刻 | `0x4c0751 → 0x4c0b84`，取值失败，原版位置 `440:104` | 提交空数组 |
| 〔观测〕波形无样本，先给零格余量，再给一格可合成余量 | 先提交空数组，首个采样在 `0x4c087a → 0x4c0e69` 余数除零，原版位置 `170:19` | 首个样本为双声道零 |

〔未知〕上述三种人为输入能否出现在正常对局。机器码只执行到失败入口。实际 Godot 检查使用有效资源，按两端共同的缓冲长度比较 PCM，不推断声卡输出。无引擎的 `RecordingAudioControl` 仅用于回归旧夹具。

〔逐位〕本轮开发版 Godot 和原版各运行水平、斜线两组。每组各有 24 次事件回调，均通过弱引用传递同一事件指针。水平线前 4,991 个、斜线前 10,879 个双声道帧的位型分别相同。缓冲区余量随调度变化，复跑时取每对样本共有的前缀。

在仓库根运行，`D` 指向包含未剥符号、关闭编解码器的 Linux 发布玩家库的客户端副本。运行上一版负对照时用 `--previous` 替换 `--player`，要求脚本内登记的旧库指纹。

```bash
P=.reference/venv/bin/python
D=.gw2-build/client
for probe in audio_oneshot audio_humm; do
  "$P" -B "re/tools/$probe.py" --check --player "$D/libgw2_rebuild.so"
done
"$P" -B re/tools/audio_control_oracle.py --check
"$P" -B re/tools/audio_start_oracle.py --check
```

## 258. 贴图的键值与释放顺序

### 258.1 表内的键与送入散列器的字节

〔观测〕按[构造顺序](#97-房间模板和贴图加载器)取得同一批贴图，并不能确定销毁顺序。[键探针](../tools/texture_hash_keys.py)分别调用 Linux 和 macOS 两个架构中的 `RandomState::hash_one`，记录底层 `write` 的输入。用三个种子，六种枚举加布尔和段位编号，共 129 组。枚举在表中占 1 字节，散列时传 8 字节。布尔值传 1 字节，段位编号传 4 字节。

〔逐位〕`a7222a20` 在 `AxisMode`、`FunctionMode`、`TimeMode`、`ViewFunctionMode`、`ChatTextures` 上只传 1 字节，51 组的返回值随之改变。去掉五个 `repr(u8)` 后，复原 Linux 玩家库的 129 组输入和返回值均与三份原件一致。`TurnMode` 原先已经一致。〔推断〕原作者具体用了何种声明仍无直接证据。

〔逐位〕[构造与释放探针](../tools/texture_storage.py)执行 Linux `0x4c9190` 和复原库的 `new`。对每个种子分别让所有 `unreference` 返回假或真，执行最后一个强引用的 `drop_slow`（原版 `0x526d80`）。每次比较 355 次散列写入、12 张表的容量与控制字节、113 个表项、6 个直接句柄和 119 个释放位置。下表以第一次取用的 `k0` 区分种子，`k1` 为 45678。中列实验只在旧库送进散列器前补齐五类键，保留同一份构造和析构代码。

| 初始 `k0` | 旧库释放位置不同 | 旧库仅补宽度 | 复原库 |
|---|---:|---:|---:|
| 12345 | 15 | 0 | 0 |
| `u64::MAX` | 12 | 0 | 0 |
| `0x3210fedcba987654` | 9 | 0 | 0 |

〔观测〕[四端桶位对照](../tools/texture_buckets.py)中，Mac Intel 与 Linux 相同，Mac ARM64 与 Android 相同。第三组中两种架构的帽子表在桶 24、25、28、31 处不同。Mac 两端插入第 85 个资源 `mad_hair` 前，32 个控制字节相同，散列结果均为 `0x1d2725a87b7ec607`。Intel 在 `0x10a34e` 按 16 字节扫描，从 7、23 开始，落在 24。ARM64 在 `0xaae38 / 0xaaf0c` 按 8 字节扫描，从 7、15、31 开始，落在 31。各端的 119 个键值和句柄仍相符。〔未知〕其他种子下的桶位分布。

### 258.2 加载失败与查表失败

〔观测〕Linux `0x4b1c80` 进入 `0x40be90`，用 `Texture2D` 类型提示加载。逐个让 119 个位置返回空资源或转型失败，两组都停在 `0x4b1f05` 前的 panic 调用，位置为 `save_load.rs:35:42`。错误类型的原句柄先释放。实验用模拟引擎返回值，未执行栈展开，无法据此断言真实引擎遇到损坏文件时的最终画面或退出方式。

〔观测〕旧库用空提示。令路径不存在、加载返回空、转型失败三种情况分别覆盖 119 个位置并关闭所有备用路径，旧库 357 次都带着剩余 118 个句柄返回。复原库现直接持有六个 `Gd<Texture2D>`，在这些输入上均于相应路径停止。保留复原工程的本地资源回退，逐类在五处提供 `ctex / png / webp / svg` 之一，60 次构造均补齐全部句柄。离线的可空记录只在[离线贴图表](../scaffold/texture_catalog.rs)使用。

〔观测〕构造后查询已有表时，Windows 2.0.60 的 [17 个取图方法](../tools/windows_resource_check.py)共检查 295 次。11 个查询允许返回空。聊天图标查不到时走 `unwrap_failed`，其余 5 个方法直接返回所选句柄。按键对应关系见[§191](#191-纹理构造函数与按钮查表参数)。

〔观测〕Godot 4.7.2 的原路径 `res://axis_option_0.svg` 在游戏里可用 `Texture2D` 读取，直接读 `res://assets/axis_option_0.ctex` 时该提示返回空，`CompressedTexture2D` 成功。编辑器扫描时还可能缺少源 SVG。复原端仅对直接读取的 CTEX 使用具体类型。原素材两次导入、142 条路径及一个别名的图像散列和缓存关系复测见[§190](#190-贴图路径与缓存对象)。另在独立目录用 `extract_assets.py --fill-missing` 生成替代资源，两次导入并启动玩家版。两个根节点逐次创建、释放时，原素材和替代素材均为每份 119 个引用、118 个不同对象，均在释放后归零。此处只比较替代资源的计数。

在仓库根运行。`D` 是未剥符号的 Linux 玩家客户端副本，`OLD` 指向 `a7222a20` 的同配置库。没有旧库时可以省略 `--previous`。最后两项在仅回环网络中运行。

```bash
P=.reference/venv/bin/python
for f in texture_hash_keys texture_storage; do
  "$P" -B re/tools/$f.py --check --player "$D/libgw2_rebuild.so" --previous "$OLD"
done
"$P" -B re/tools/texture_buckets.py --check
"$P" -B re/tools/windows_resource_check.py --check
"$P" -B re/tools/texture_paths_scene.py --check --client "$D" --reimport
"$P" -B re/tools/resource_scene.py --check --client "$D"
```

## 259. 函数字符串和候选地址的复核

### 259.1 七个旧标记对应哪些代码

〔观测〕[七行复核](../tools/f1_unknown.py)从 527 行台账的 `na=unknown` 取样。这些行现已归入 F1。保留 T82 的原值可以追溯旧猜测。这里的七行与全局表的 `unknown` 各自独立。

| Linux 记录值 | 2.0.60 证据 | 源码落点 |
|---|---|---|
| `0x4c5c00 / 0x4c5cb0 / 0x4c5d60` | 按钮表 `+32` 分别发出 16、17、12 号请求。无客户端时不发。两个状态都检查了闭包持有的玩家编号和借用释放 | `GraphwarSetupControl::connect_entry_buttons` 中添加士兵、移除士兵、移除玩家的闭包 |
| `0x5153f0 / 0x520100` | 同一表的 `0x961fc8 / 0x961fc0`，分别借用与消耗捕获的 `Rc` | `GraphwarBackend::subscribe_to_event_with_id` 的事件代理，`FnMut` 与 `FnOnce` 两个入口 |
| `0x4eb86a` | 落在 `0x4eb868` 的 `83 c0 fd` 末字节。旧 AI 在 `0x51d312` 经 `0x9bc250` 调到 `0x4eb830`，Android 为 `0x44510c` | `MathFunction::remove_offset` |
| `0x4eccb3` | `0x4ec160..0x4ed66e` 内 `log` 写入右括号前的汇合点。Android 为 `0x445a38` | `MathFunction::to_string_recursive`，Linux 有 19 处直接递归调用 |

〔观测〕后两行按历史切段留下的 `real-missing` 候选都落在已有函数内部。这次没有增加独立入口。原版行号 `math_function.rs:52:43 / 53:43` 都通向索引移除的异常路径。求值游标到达末项且末项为常数时，先移除游标指向的常数，再移除首项。第一步在 Linux `0x4eb8c0` 触发长度为零的搬移，第二步在 `0x4eb8d8` 搬移余下的词元。

〔逐位〕[偏移量对照](../tools/function_offset.py)运行 Linux、Android 原件和 Linux 玩家库。109 组原有输入中 3 组触发错误，33 组改变向量，共移除 71 层，记录 142 次搬移。另加 8 组边界，20 层对应 40 次搬移。三端核对了正常返回的词元字节、错误分支和搬移序列。旧玩家库 `b835bbe0` 在这 8 组也给出相同向量，但 `pop` 省掉了 20 次零长度搬移。

### 259.2 返回槽与临时字符串

〔逐位〕[打印对照](../tools/function_string.py)使用 1,049 组输入，记录 5,071 次进入和 5,065 次正常返回。四组进入错误分支，其中两组还留有未返回的父帧。原版 Linux 和新旧玩家库的正常返回游标、字符串容量和 UTF-8 字节均相同。

〔观测〕以 `(y'+2.00)` 为例，原版在 `0x4ed3a8` 把容量从 8 扩到 16，写右括号及父帧的 24 字节返回槽，然后才在 `0x4ece3d / 0x4ece55` 释放右、左两棵子树的字符串。旧玩家库 `a7222a20` 的右子串提前释放。非法括号报错时，原版的格式化参数间接指向输入向量，旧库指向栈上词元副本。探针在进入 panic 运行时前停止。

| Linux 轨迹 | 原版 | 旧玩家库 | 当前玩家库 |
|---|---:|---:|---:|
| 按操作及参数位置区分的递归返回地址 | 19 | 3 | 19 |
| 父返回槽已写完才释放右子串 | 860 | 0 | 860 |
| 父返回槽已写完才释放左子串或一元子串 | 2,551 | 2,551 | 2,551 |
| 与原版的扩容和释放次序不同的输入 | 0 | 154 | 0 |

〔观测〕三端各有 4,455 次分配、4,540 次扩容。旧库的 154 组差异共交换 175 对相邻操作。另测五个二元运算各五例，旧库有 15 例换序，当前库全部相符。复原端借用词元，连接字符串时保留子串直至表达式求值结束。调试构建把一元、二元拼接放在两个局部函数内，避免为所有分支同时预留大块栈空间。默认和 GDExtension 测试都覆盖 2,000 层 `sin`。〔未知〕原作者具体写法、其他优化配置的递归布局及异常展开行为。

### 259.3 区分唯一位置、排除候选和内联引用

〔观测〕[名称表](../fixtures/name_to_addr.tsv)的 743 行中，310 行有两端分别唯一的 `(file,line,col)`，13 行保留消去法候选，2 行来自交叉裁决，1 行来自构造观测。合计 326 个不同的 Linux 地址。另有 2 行内联、170 行歧义、245 行未知，独立地址留空。唯一位置只证明对应函数引用了该键。独立 Linux 扫描器在 310 行都找到了所展示的文件和行号。

〔观测〕[候选复核](../tools/name_candidates.py)重算旧版 `94977e1b` 所用的传播过程。旧表 16 行的说明提到消去法，其中 15 行原来标为唯一锚。13 个保留候选另有指令或运行证据，包括两端 11 次状态设置和 4 组时钟边界。下列三行要单独处理。

- `FunctionRandomizer::mutate_function`。Android `0x4475fc` 与旧候选 `0x748000` 仅共享标准库 `index.rs:1031:55`。后者另有 23 个 `miniz_oxide` 解压位置。Linux 的 `0x51be93 / 0x51e029 / 0x51e083` 都经 `0x9bc288` 到 `0x4ee3a0`，再由 `0x4ee5c9` 调到词元 `Splice` 收集。Linux、Android、Windows 与 macOS 双架构在[变异对照](../tools/function_mutation.py)的 128 例和 1,565 个随机字上相符。
- `GraphwarGameRecorder::save_game`。原始传播指向 `0x508910..0x508cd6` 内部的 `0x508aba`。保留早已人工修正的 `0x3d5740`，调用点为 `0x3a70a1 / 0x3b3f96`。
- `GraphwarColorManager::set_color`。Android `0x49cd74` 有独立符号，Linux 的 `0x3e3cb2 / 0x3e3cc9` 在远程事件处理函数里入队、插表。和 `GraphwarGameStateManager::report_fired_function` 一样，只记录内联证据。两行都曾占用 `0x3e2830`，按地址装入字典时最后一行覆盖外层 `handle_server_remote_event`。

〔观测〕`GraphwarNameManager::new` 的旧行把证据等级挪进了行号列。Linux `0x517e63 → 0x519100`、Android `0x40a534 → 0x40af68` 均为第 20 个管理器，订阅新连接和实体移除。保留 Linux 地址，行号留空。

〔观测〕保留[历史留出评测](../fixtures/hybrid_names_eval.tsv)。按当前地址表对已保存预测重新评分，分母仍为 326。换入正确的变异入口，并恢复远程事件处理函数的名字。顺序轴从 68 到 69，指纹轴从 272 到 274，混合轴从 288 到 290。没有重新训练、调权或生成指纹。这是历史方法的标签订正，不能换算为源码复原进度。

```bash
P=.reference/venv/bin/python
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
cargo build --locked --offline --release -p gw2-rebuild --no-default-features --features player-build
SO="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
for f in function_offset function_string; do "$P" -B "re/tools/$f.py" --check --player "$SO"; done
for f in f1_unknown name_bridge name_candidates manager_constructor_oracle function_mutation remote_dispatch_oracle appearance_sync; do
  "$P" -B "re/tools/$f.py" --check
done
"$P" -B re/tools/loc_xrefs.py check-tsv
"$P" -B re/tools/hybrid_names.py selfcheck
"$P" -B re/tools/test_name_bridge.py
```

## 260. 键盘派发与光标编辑的临时量

〔观测〕[键盘探针](../tools/keypad_dispatch.py)从七节点树取得订阅表，运行 Linux 2.0.60 的 `0x4ef560 / 0x4e42a0`。保留两个管理器、根回调、后端和编辑方法，替代 Godot 接口、通道发送和客户端开火入口。按 324 个命令各测点按和长按，另测 36 个开火组合、279 个既有位置与 117 个额外位置各四个编辑键，共 2,268 例。包含换行、变体选择符和内嵌 NUL，实际场景未必能输入这些值。

〔逐位〕原版、旧玩家库（`a7222a20`，SHA-256 前缀 `20669af2`）与本次玩家库的命令、通道接管文本、客户端收到的文本、光标参数和 2,066 次子串选择参数相符。〔观测〕普通路径 2,267 次，键盘路径 2,255 次，其中绑定输入框 2,207 次。另有 12 例移除外部管理器后经订阅表派发。下表同一次操作可计入多行。

| 计数 | 原版 | 旧库 | 当前 |
|---|---:|---:|---:|
| 341 个非空长按各处理两帧，清除计时的写次数 | 341 | 682 | 341 |
| 直接传 `&str` 插入文本 | 609 | 0 | 609 |
| 后端内部释放的非空开火副本 | 18 | 8 | 18 |
| 四键各四种长度的子串返回地址 | 16 | 8 | 16 |
| 与原版释放或借用顺序有差异的输入 | 0 | 1,511 | 0 |
| 与原版插入或后端调用方式有差异的输入 | 0 | 635 | 0 |

- 〔观测〕长按无计时值时原版不再写回空值。旧库多写一次，两边都只派发一次。普通回调 `0x3a5660` 发送命令。键盘回调 `0x3a5620` 直达后端 `0x514a10`，先复制文本（26 次），再检查客户端（14 次命中），两条路径的非空副本都从 `0x514af0` 返回。复原端去掉了携带字符串的动作返回值，测试改在实际客户端请求处记录。
- 〔观测〕Linux `0x4f4363` 与 [Mac 双架构调用点](../tools/keypad_sites.py)中的 ARM64 `0xbc6f0` 对应直接传入字符串切片。移动和删除时，读出全文并格式化后先释放 Godot 字符串，保留 Rust 全文和匹配子串至对应操作结束。例 `πsqrt(sin(x)` 从列 6 右移至 10，`sin(` 在设列之后才释放。返回地址反映本次编译的调用点，原作者是否提取了内联辅助函数仍未知。
- 〔观测〕注入列 `-1`，左移、右移、退格、向前删除均在读正文前进入转换错误，原版行号依次为 253、145、97、198。另注入 `i32::MAX`，右移在借用底层控件后、设列前报错，原版行号 189。正常操作未见这五种输入，也未证实上述差异改变玩家可见结果。

〔观测〕[双场景检查](../tools/function_button_live.py)运行真实 Godot。开发版和玩家版分别与原版对照 1,238 例各三帧、774 组物理键各两次采样、32 组焦点路由、回车、15 步长按各三次采样和三档字号。长按现在按原版每一步的文本与光标检查。配套的[信号探针](../tools/input_signal_lifetime.py)改用 `FunctionMode` 自身的哈希实例构造图标表，在 Godot 构造与析构接口跟踪 `Callable` 和方法名，允许 Rust 内联构造器。

`keypad_dispatch.py` 的上游建树检查和双场景运行器的原件校验需启用 Python 断言。使用未剥符号的玩家库，在仅回环的网络中运行场景检查。可另加 `--previous` 传入上述旧库复核差异。

```bash
P=.reference/venv/bin/python
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
cargo build --locked --offline --release -p gw2-rebuild --no-default-features --features player-build
SO="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
"$P" -B re/tools/keypad_sites.py --check
for f in keypad_dispatch input_signal_lifetime; do "$P" -B "re/tools/$f.py" --check --player "$SO"; done
"$P" -B re/tools/function_button_live.py --client client
"$P" -B re/tools/input_room_live.py --client client --check
```

## 261. 编辑和开火时的回合借用

〔观测〕Linux 2.0.60 的提交回调把缓存副本交给 `GraphwarGameClient::fire_function`（`0x516510`）。它在 `0x51652e` 先调用 `update_function`（`0x516ad0`），返回后重新取回合名单。两轮各有一个共享借用。

| 阶段 | 取得回合管理器后建立借用 | 归还借用 | 冲突时的原版源码位置 |
|---|---|---|---|
| 更新文本 | `0x516b3f` | `0x516e5b` | `src/graphwar_game_client.rs:173:41` |
| 请求开火 | `0x51657d` | `0x516804` | `src/graphwar_game_client.rs:159:41` |

〔观测〕[请求探针](../tools/function_requests.py)先用原版的 22 个客户端模块。交叉模式的两组散列初值给出 `[7,11,22]` 和 `[22,7,11]`，本地玩家为 7、22。分别把无人、7、7 与 22 标为机器人，合计运行 12 次编辑或回车回调。共享借用覆盖本地玩家与机器人管理器查找、名单复制和筛选、有合格玩家时的请求入队。释放名单和两个管理器句柄后才归还借用，最后释放回合管理器句柄。内部名单锁只保护取名单这一段。

〔观测〕再将三个模块的查询结果替换为可控句柄，其余仍执行客体里的回调、缓存、回合、名单查表和事件队列。分配与系统调用由宿主提供。经编辑、回车、键盘及三个对应的单次调用入口，另加直接更新和开火，共 258 例。包含排队跨尾、暂存、空文本、内嵌 NUL、模块缺失和借用冲突。157 例正常返回，101 例在首个错误处停止，不含异常展开。

| 与原版比较 | `fe46794a` | 本次玩家库 |
|---|---:|---:|
| 所比轨迹相同 | 34 | 258 |
| 仅回合借用的起止位置不同 | 203 | 0 |
| 最终同为借用错误，但先查了其他模块 | 8 | 0 |
| 首个错误由借用冲突变成缺模块 | 13 | 0 |

〔逐位〕两版缓存与请求的文本字节、事件种类、顺序和玩家编号都与原版相符。〔观测〕146 例未入队，49 例只更新，58 例先更新再开火，5 例只开火。最后五例特意在取第二份名单时才加入合格玩家。同样能构造第一轮选 7、第二轮选 22。两轮都按当次顺序选首位本地真人。

〔未知〕正常对局中能否在两轮之间改变名单，或同时遇到回合独占借用和本地管理器缺失。调用点未用到的原始 Rust 返回类型也未确定。复原端保留供诊断使用的布尔返回值。可另加 `--previous` 指向 `fe46794a` 或 `f3c46832` 的已核旧库。

```bash
P=.reference/venv/bin/python
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
cargo build --locked --offline --release -p gw2-rebuild --no-default-features --features player-build
"$P" -B re/tools/function_requests.py --check --player "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
"$P" -B re/tools/input_delivery_oracle.py --check
"$P" -B re/tools/backend_requests.py --check
cargo test --offline --test input_delivery_truth
```

## 262. 按钮管理器的具体类型

〔观测〕[macOS 两个架构的符号](../fixtures/macos_symbols.tsv)同时保留了 `ButtonManager` 的 `find_buttons`（Intel `0x4be50`、ARM `0x4b8d8`）和 `new`，以及 `FunctionButtonManager` 的 `find_buttons`（`0x63dc0`、`0x4ca70`）和 `new`。这些方法和构造闭包的接收类型都没有显式类型实参。Linux 的递归、按钮借用、订阅和释放顺序见[两个按钮管理器](#2481-两个按钮管理器)。

〔推断〕两种管理器直接持有 `Vec<Gd<GraphwarButton>>`，函数管理器另持有 `Gd<GraphwarFunctionInput>`。两个构造入口和递归入口均接收 `Gd<Node>`。去掉旧库为离线测试引入的泛型和节点遍历接口。替身只在验证区模拟节点接口，编译相同的两份管理器源码。原版是否有未显现的默认类型参数仍未知。

〔观测〕以下反例用 rustc 1.96.0 和 1.100.1 分别编译。三项输出为 `Handler`、`Handler<u64>`、`Required<u32>`（忽略模块路径和顺序）。省略类型实参也会出现在有默认值的泛型上。不能仅凭反解名称统一删除其他模块中的泛型。

```bash
d=$(mktemp -d)
cat > "$d/check.rs" <<'RS'
pub struct Handler<T = u32>(pub T);
pub struct Required<T>(pub T);
#[inline(never)]
pub fn observe<T>(input: T) { std::hint::black_box(input); }
pub fn drive() { observe(Handler(3u32)); observe(Handler(5u64)); observe(Required(3u32)); }
RS
rustc --edition=2021 --crate-name proof --crate-type lib -C symbol-mangling-version=v0 --emit obj "$d/check.rs" -o "$d/check.o"
nm -C "$d/check.o" | grep -F 'proof::observe::'
```

〔观测〕发布版检查先找出两个无显式类型实参的递归入口，再核对同一棵七节点树上三组类型匹配产生的 1、6、8 个订阅和已装入的回调。另跑[键盘派发的 2,268 例](#260-键盘派发与光标编辑的临时量)和两组实机场景检查。覆盖 1,238 个按钮用例、774 个物理按键用例、32 个焦点用例和 15 步开火操作。替身测试不用于判定 Godot 句柄的大小。

```bash
P=.reference/venv/bin/python
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
cargo build --locked --offline --release -p gw2-rebuild --no-default-features --features player-build
SO="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
"$P" -B re/tools/button_subscription.py --check --player "$SO"
"$P" -B re/tools/keypad_dispatch.py --check --player "$SO"
cargo test --offline --features gdext-bindings --test function_button_truth
# 将 CLIENT 设为已导入且装有上述库的客户端副本
"$P" -B re/tools/function_button_live.py --client "$CLIENT"
"$P" -B re/tools/input_room_live.py --check --client "$CLIENT"
```

## 263. 射手豁免的实际分支

〔观测〕在 Linux 2.0.60 新建的本机交叉模式房间中，双方各有两名士兵。[进程探针](../tools/shooter_immunity_live.py)用 `0x4500c0` 标记服务端线程，在 `0x3c3dce` 读取每条轨迹。对每次编号比较单步走过 `cmp` 和 `je`，核对编号、零标志和实际后继。普通循环也可到达相同的尾部，单数尾部会多算。探针以回放中的射手号、起点和终点横坐标识别实际发射，坐标容差 `1e-12`。

| 两轮独立运行 | 轨迹 | 编号比较 | 相同并跳过 | 其他实体 |
|---|---:|---:|---:|---:|
| 6 个房间的服务端线程 | 12 | 48 | 12 | 36 |
| 其他线程，含机器人试算 | 954 | 3,816 | 954 | 2,862 |

每轮输入一次 `0` 和两次 `sin(17*x)`。非空分支 `0x3c4452` 比较相等后到 `0x3c4640`，其余到 `0x3c445c`。4 发正弦弹道都回到过射手半径内。其中一发的点下标 `0..108`、`363..428` 和 `434..474` 落在半径内，仍只按实体跳过一次。区间两端都包含。随机地图会改变轨迹长度与回入次数。

〔观测〕[房间探针](../tools/shooter_immunity_oracle.py)在原版 22 模块房间中用事件指定站位。前 12 行[样本](../fixtures/shooter_immunity_truth.jsonl)共 151 步，15 条轨迹上比较 30 次、跳过 15 次。复原端按开火前的实际出手顺序选择对应样本，逐步比对通知和抽取的状态。仅两个死亡通知互换或下述经原版验证的一对通知互换允许异序。

- 起点 `(−4,0)`，输入 `20*(x+4)*(0.4-(x+4))`。射手半径内的下标为 `0..50`、`133..194`。重合的另一单位在下标 0 被击中，移到 `(−3.25,−0.25)` 后在 160 被击中。
- 在起点放半径 0.1 的障碍，轨迹只剩首点。半径 0.5 的目标距起点 0.49 时中弹，距离恰为 0.5 时幸存。种子 77 和 1 下 tick 60 的 `DestroyObstacle` 与 `LifeInfo` 先后相反，判定结果和后续状态相同。
- 两名射手同时输入 `0`。普通函数、微分方程各观察到两种出手顺序，均在下标 801 互相击中。仅发开火请求而未更新函数时仍有 3,094 点。发 `x/` 有 1 点。缺少射手位置时未生成这条轨迹。

〔观测〕采样器 `0x3c258d..0x3c259b` 先写首点和长度。仅最后一行合成对照在 `0x3c30c7` 将返回长度从 2,667 改为 0。此时 `0x3c3e81` 比较两次，射手到 `0x3c3e30`，另一单位到 `0x3c3e88`，未命中的距离位型为 `0x7fefffffffffffff`。〔未知〕自然对局中能否产生空向量。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/shooter_immunity_oracle.py --check
for i in 1 2; do
  unshare --user --map-root-user --net bash -ec 'ip link set lo up; .reference/venv/bin/python -B re/tools/shooter_immunity_live.py --check'
done
cargo test --offline --test room_cycle_truth shooter_immunity
```

## 264. 战役首回合的输入与采样

〔观测〕[客户端回调检查](../tools/campaign_callback_inputs.py)在 Linux 2.0.60 注册原版回调，提供可行动的本地玩家。在普通顺序、普通同时、微分顺序三种组合各试 8 个文本。编辑追加更新，提交 `fire` 追加更新和开火。〔逐位〕提交的两个请求由 `0x504500` 序列化，补两字节大端长度后与[服务端探针](../tools/campaign_function_rules.py)的输入相同。〔观测〕另 8 个无回合的普通顺序对照只缓存文字。

〔观测〕每个文本重建一次原版服务端。固定时钟和熵，种子 77。在 `level_9/15/18/20` 派发前额外取两次随机数以获得真人先手。以开局事件中最后一次有效位置为准。`level_11/14` 同时回合用脚本给另一玩家提交 `x/`。经过 `0x3dee00` 收包，核对 `0x475f50 / 0x4754c0` 的阶段、玩家和文本，再查 `0x470eb0 → 0x3c2bc0` 的开火配置。进入同步阶段后重送 `x`，21 关均只见 tick，无再次解析或采样。

| 提交 | 同关同起点，比较碰撞前的坐标 |
|---|---|
| `0`、空串、`y'` | 三者逐位相同 |
| `y` | `level_0..15` 与 `0` 相同，`level_16..20` 与 `0` 不同 |
| `x` | 每关均与 `0` 不同 |
| `x/` | 只保留起点 |
| `sin(x)+0.125*y`、`(X+π` | 每关均得到开火与采样事件 |

〔逐位〕21 关各 8 发，共 168 发。比较服务端实参和返回值、一份不含关卡状态的原版数学调用、独立运行的 Linux 优化玩家库。校正文本、解析后标签与数值 token 的有效位以及 `0x3c2530` 返回的 541,935 个采样点（每点两个 f64）全部相同。普通模式走 `0x3c5c50` 校正，微分模式直接使用原文。两者均走 `0x4ed670` 解析。数学库调用共用宿主 Linux 实现。

〔未知〕其他写法、布局、后续回合和跨平台结果。回调与收包分开执行，未模拟输入法或从选关页逐键输入。机器人决策、截断和输赢不在这一组比较内。

```bash
P=.reference/venv/bin/python
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
cargo build --locked --offline --release -p gw2-rebuild --no-default-features --features player-build
"$P" -B re/tools/campaign_callback_inputs.py --check
"$P" -B re/tools/campaign_function_rules.py --check --player "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
```

## 265. 坐标轴显示与实体障碍

〔观测〕[坐标轴对照](../tools/campaign_axis.py)查 Linux 2.0.60 关卡表，坐标轴字段为 0 的只有 `level_15` 和 `level_20`。向 `AxisDrawer::draw`（`0x4e05b0`）单独输入四档模式，画布 1702 × 914，`NoAxis / OnlyMain / EveryFive / EveryUnit` 分别调用画线接口 0、2、20、102 次。未测屏幕像素。

〔观测〕每次重开战役，固定同一随机流。原版写入 `NoAxis` 后，在 `0x4a7d5b` 或 `0x4ac8ee` 只改动 `GraphwarModeManager +0x19` 一个字节，0 组原样运行。进入布局闭包时核对新值。第一次通知直接取指令中的 `NoAxis`，新连接收到的第二次通知才反映改值。除已单验的坐标轴通知外，同关同式的开局事件相同。

〔逐位〕每关三式、每式四档，共 24 发。逐组对比同关同式的 600,000 字节障碍掩膜、截断前后轨迹、命中记录、从提交到换人所采各步的出站帧和结算后的掩膜，四档均相同。下标从 0 起。命中顺序为先队友 92，再敌人 99。

| `level_15` 普通函数 | `level_20` 微分方程 | 采样点 → 保留点 | 命中下标 | 撞障下标 |
|---|---|---:|---|---|
| `0` | `0` | 4,984 → 185 | 无 | 184 |
| `1.4*x` | `1.4` | 2,896 → 1,303 | 892 | 1,302 |
| `-10.15*exp(-0.28*(x+21.72))` | `2.842*exp(-0.28*(x+21.72))` | 5,415 → 5,415 | 987、2,872 | 无 |

〔观测〕追踪到覆盖模式字节的读取位于 `0x44eae0` 与 `0x5185d3`，涉及房间信息与模式补发。正对照保持 `NoAxis`，仅用 `0x3f17a0` 在 `(−19.32,−5.4)` 放半径 0.6 的障碍。两关末式在碰撞前仍有相同的 5,415 点，碰撞后均只剩 491 点，命中归零。

〔逐位〕表中点数相同不保证跨关逐点一致。输入 `0` 时，起点高度都是 `-10.334851838651069`。第二点普通模式取 `-10.335`，微分方程仍为原高度。〔未知〕其他布局与回合的具体结果。

```bash
.reference/venv/bin/python -B re/tools/campaign_axis.py --check
```

## 266. 本地订阅键与连接转发名单

〔观测〕[连接订阅检查](../tools/connection_subscriptions.py)复核本地登记路径。Linux 2.0.60 的 `0x3d38f0` 识别 `subscribe_event` 后，`0x3d47a2..0x3d47bd` 填入空串和零编号，`0x3d47cf` 组装判别值 3，`0x3d47da` 当即调用 `0x3e6830` 析构临时值。`0x3d47df` 取判别值 3 继续登记，参见[订阅键与回调投递](#109-订阅键与回调投递)。

〔观测〕从五份原版映像独立读取注册参数。核对单独调用、批量名称的指针和长度、步长、循环边界、虚表 `+32` 的闭包和对应方法。客户端 2 项单独登记、24 项批量转发，服务端 6 项单独登记、37 项批量转发。以下各列为批量注册调用点和 `forward_event` 入口，Windows 列使用 RVA。

| 映像 | 客户端 | 服务端 |
|---|---|---|
| Linux | `0x459ddd → 0x459690` | `0x450e9d → 0x45a560` |
| Android | `0x48b2f4 → 0x48ac54` | `0x483e6c → 0x48badc` |
| Windows | `0x181023 → 0x1808e0` | `0x1a14b8 → 0x19f460` |
| macOS Intel | `0x371b9 → 0x36b00` | `0x53149 → 0x51c80` |
| macOS ARM | `0x14d4a8 → 0x14ced0` | `0xf5970 → 0xf4650` |

五份名单都没有 `Subscribe`。各取服务端映像的内存副本，将 `life_info_event` 替换为等长的 `subscribe_event`，均能在原位置读出 3。Linux 合成上行 `0x3e00e1` 和下行 `0x3e4267` 都记为未处理。1,717 帧中有 163 个上行 `TickRequest`、144 个下行 `LifeInfo`，没有 `Subscribe`。〔未知〕是否有独立写流或动态生产路径，未发现可确定真实收发双方和字段语义的样本。

〔观测〕[协议目录复算](../tools/protocol_observations.py)按来源分别核对 74 行。1,717 帧含 56 种。401 份回放的 103,183 条记录含 32 种，新增两种。早期[对局记录](../fixtures/protocol_match.jsonl)剔除两条局域网广播后 84 条，另增三种。三份样本合计 61 种，未见 13 种。回放只证明记录了对应事件。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/connection_subscriptions.py --check --list
"$P" -B re/tools/protocol_observations.py --check --snapshot .reference/replays/gw2-replays-snapshot/replays
```

## 267. 连接入口的借用范围与线程捕获

〔观测〕[客户端借用探针](../tools/client_connection_scope.py)分别从 Linux 2.0.60 的 `connect`（`0x518320`）和 `disconnect`（`0x516370`）进入。在真实的 22 项客户端模块表上构造读者、写者或空表。命中时 `0x46b180` 将连接处理器的强引用从 1 增为 2。先归还本次对容器的共享借用，再对连接处理器取写借用。若容器已有一个读者，容器计数依次为 2、1。缺项的 `unwrap` 入口仍持有本次容器借用。

| 条件 | 建连与断开调用点 | GOT 槽与目标 | 原版 `graphwar_game_client.rs` |
|---|---|---|---|
| 模块容器已有写者 | `0x5183a1`、`0x5163f1` | `0x9ba878 → 0x925320` | `152:22` |
| 查找结果为空 | `0x5183ae`、`0x5163fe` | `0x9ba870 → 0x925410` | `152:49` |
| 连接处理器已有读者或写者 | `0x5183bd`、`0x51640d` | `0x9ba6d0 → 0x9252f0` | `93:57`、`118:57` |

〔观测〕容器冲突的格式化入口 `0x92fd00` 写出 `RefCell already mutably borrowed`，处理器冲突的 `0x92fd20` 写出 `RefCell already borrowed`。旧注释所推断的处理器文案误用了前者。每个入口 10 组，合计正常取得 4、容器冲突 6、缺项 4、处理器冲突 6。旧优化库 `bc57b1e3` 在最后 6 组走 `Result::expect`。改用直接写借用后，20 组的操作序列、停止点类别和报错文案均一致。探针在取得处理器写借用或 panic 路径停止，不展开栈。故意制造的冲突不说明普通断线能触发 panic。

〔观测〕[两架构符号和线程调用链](19-android.md#72-两条-linux-严格类型记录)将 `0x438880` 归入 `0x45a340` 的 `connect::{closure#0}`。[线程探针](../tools/stream_lifetime_oracle.py)从两边的客户端入口启动，在原版 `0x439e80` 和玩家库的系统线程创建处截获真实捕获，接管线程调度与系统 I/O。原版 48 字节环境依次传入 32 字节的地址、流的 Arc 和状态的 Arc。复原端移除手写的环境与 `connect_thread` 助手。两个地址现共用一个源码落点，计数见[§72](#72-绘制事件与共享源码落点)。〔未知〕原作者的局部变量名、闭包写法和实际线程交错。

〔逐位〕两组都分发 9 条事件、读 5 次、关流 1 次。断开两次再释放有 98 次变化和调用，写 4 次计 192 字节。保持连接直接释放有 78 次变化和调用，写 3 次计 134 字节。两边的分步记录、事件和输出字节一致。范围沿用[§244 的流测试](#244-共享连接的存储与房间提供端退出)，不包含实际远端响应。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
cargo build --release --locked --offline -p gw2-rebuild --no-default-features --features player-build
P=.reference/venv/bin/python
L="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
"$P" -B re/tools/client_connection_scope.py --check --player "$L"
"$P" -B re/tools/stream_lifetime_oracle.py --check --player "$L"
cargo test --offline --test server_lifetime_truth backend_drop_unwinds_without_sending_stop_on_client_borrow_failure
```

## 268. 断线回调与封禁借用

〔观测〕[连接回调探针](../tools/connection_callback_lifetime.py)运行 Linux 原版和优化玩家库，各 36 组。控制套接字写入结果、文件描述符与模块查询边界，保留来宾程序的查表、借用、入队和移除操作。按操作和 panic 类别比对，不要求两份源码行号相同。`fe46794a` 的 33 组有顺序或分支差异，当前 36 组均与原版吻合。以下数量只计这些特定输入。

- 〔观测〕客户端 `0x459690` 写失败，仍持流锁分发断线事件后才析构错误。服务端广播 `0x45a560`、单发 `0x45aab0` 及移除中的转发，均先将断线事件入队并归还队列借用，随后析构错误。用带受控析构的 `io::Error` 观察顺序，原版看 24 字节释放，玩家库看 32 字节载荷的释放入口。实际系统错误未必带该载荷。
- 〔观测〕`0x45a7b0` 在 `0x45a7fd` 复制非空原因。表非空时在 `0x45a818` 先查一次连接，随后在 `0x45a8d8` 以局部事件转发，`0x45a8eb` 才开始移除。命中时有三次连接表哈希，写失败依旧关闭流、删除末次收包记录和地址记录。归还地址表借用后释放原因副本（`0x45aa04`）。没有连接也会复制和释放原因。〔未知〕未见第一次查表结果控制转发，保留单独查询，原源码表达式待定。
- 〔观测〕`0x45ad30` 分别共享读取玩家和房主地址，哈希点为 `0x45ada6`、`0x45ae5d`。即使没有玩家地址也查房主。玩家地址存在且不等于房主地址时才独占插入（`0x45af5e`），包括房主地址缺失、IPv4 与对应 IPv4 映射 IPv6。两编号同 IPv4 或同 IPv6 时，另有读者仍可返回。已有读者且需要写入才在 `238:34` 冲突，已有写者则先在 `234:42` 失败。
- 〔观测〕缺模块时走 `Option::unwrap`。原版 `graphwar_server_connection_handler.rs` 接入、移除、封禁与清空封禁分别落在 `207:97`、`224:97`、`233:105`、`247:97`，收包与过期所用时钟落在 `258:99`、`291:105`。这些都是人工缺项测试。

复跑沿用[§267](#267-连接入口的借用范围与线程捕获)的优化玩家库。两个新探针各可追加 `--previous`，只接受各自固定指纹的旧库。省去 `--player` 可单独检查原版。

```bash
"$P" -B re/tools/connection_callback_lifetime.py --check --player "$L"
for tool in ban_lookup_oracle connection_option client_connection_oracle server_connection_oracle broker_stream_oracle; do
  "$P" -B "re/tools/$tool.py" --check
done
```

## 269. 原版符号中的模块级类型

〔观测〕[类型检查](../tools/project_types.py)读 Android 2.0.60、macOS 2.0.60 双架构与 Windows 2.0.60 的符号。只在 [82 个模块](coverage-matrix.tsv)内取 `graphwarrust::模块::名称`。区分类型实参或 `<类型>::方法` 中的名称与旧式 `名称::方法` 的前缀。后者也可能是子模块。同一映像中两类同时出现时只计前一类。

| 映像 | 出现在类型位置 | 只见于方法路径 |
|---|---:|---:|
| Android ARM64 | 175 | 15 |
| macOS Intel | 200 | 0 |
| macOS ARM64 | 200 | 0 |
| Windows x64 | 176 | 16 |
| 按模块和名称去重 | 200 | 1 |

〔观测〕只有 `server_broker_request_connection::ServerBrokerRequestConnectionServer` 在四份中都没有类型实参或显式的类型位置。Windows 可见 `read_event` 和 `send_event`。四个自由函数另查声明，三个静态项、自动生成路径、根类型和模块范围外的路径另列。两种 Mac 的 `<…::effect_drawer::EffectData>::new` 与 `RawVec<…::effect_drawer::EffectParticle>::grow_one` 分别给出组与单粒的类型路径。共用扩容代码的地址不能单独识别元素类型。

〔观测〕以 `37402329` 的源码作反例，检查报 `EffectData` 位于内层 `particles`，缺 `EffectParticle`，命中 199 项。现将二者放回 [effect_drawer](../../src/effect_drawer.rs) 顶层，旧的 `Particle`、`EffectGroup` 兼容名和单粒测试入口留在[开发辅助代码](../scaffold/effect_drawer_model.rs)。现在 201 个名称均有同模块顶层声明，含 187 个结构体和 14 个枚举。5 个声明带泛型，默认类型参数可从符号中消失，见[§262](#262-按钮管理器的具体类型)。〔未知〕完全内联或消除的类型、原字段名、可见性及条件编译后的实际声明。此处计同名声明，不能当成结构体布局或源码的完成率。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/project_types.py --list --check
"$P" -B re/tools/test_project_types.py
"$P" -B re/tools/struct_audit.py tsv2 --check
"$P" -B re/tools/struct_audit.py tsv4 --check
```

## 270. 粒子位置与障碍锁

〔观测〕[四端调用点和内存访问](../tools/particle_position.py)按函数边界解码直接分支及列出的 x86 GOT 形式。阳性槽 `0x9bac98 → 0x3c2530` 命中 `0x3c30c1`、`0x3e2d35`。四份原版各找到 9 处查询，布点 3 处、寻路 1 处、关卡 2、4、7、12 各一处传栈坐标。另 1 处来自粒子步进，传入刚写回的位置地址。范围不含其他间接派发。

| 映像 | 步进入口 | 调用点 → 查询入口 |
|---|---|---|
| Linux | `0x4eb450` | `0x4eb585 → 0x3f15b0` |
| Android | `0x444d2c` | `0x444ee0 → 0x425474` |
| macOS Intel | `0x147c50` | `0x147d94 → 0x194e30` |
| macOS ARM64 | `0x125340` | `0x1254e8 → 0x988e8` |

〔观测〕给单粒设速度 `(1, 2)`，源 tick 10、当前 11、时长 0.001 秒。分别测空格、实格和横纵越界。Linux、Android 走无争用锁，坐标加载时锁字为 1。Mac 以替身记录 pthread 加解锁边界。四份都是加锁后才读横坐标，两份 ARM 横坐标越界即跳过纵坐标。Linux 在 `0x3f1604`、`0x3f1645` 读坐标。旧优化库 `589ff3a3…` 传栈副本并在取锁前读坐标，当前优化库已与 Linux 一样传原址并在锁内读。

〔逐位〕以上四例在四份原版、旧库和现库的查询结果及单粒偏移 0 到 40 的已写字段相同。组步长 56，粒子步长 48，相位写在粒子 `+40`。未比较末尾 7 字节填充。〔推断〕现用 `&Vector2D<f64>` 表达本次观察到的地址和读取顺序。仅凭参数寄存器和地址无法唯一反推 Rust 引用或按值传递。锁竞争与实际绘制耗时未测。

〔观测〕Mac 两架构 `draw` 的四条归一化调用均指向 `<vector2d::Vector2D<f64>>::normalise`。复原端采用 [vector2d 的归一化实现](https://docs.rs/vector2d/latest/src/vector2d/lib.rs.html#479-496)，锁定 `3.1.1`。〔逐位〕本机 Linux 优化玩家库的该函数与原版 `0x8870b0..0x88710e`（右开）连续 94 字节相同，SHA-256 为 `319cd19da8e17b1b75c074eaaf128f43b654f4fc2b93cd4cb822f6eace18de0e`。〔未知〕原版所用版本。换编译器或优化参数后，指令变化须另行核查。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
# 旧缓存没有 vector2d 时，先运行一次 cargo fetch --locked。
cargo build --offline --locked --release -p gw2-rebuild --no-default-features --features player-build
P=.reference/venv/bin/python
L="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
"$P" -B re/tools/particle_position.py --check --player "$L"
"$P" -B re/tools/effect_drawer_oracle.py --check
"$P" -B re/tools/effect_draw_oracle.py --check
```

## 271. 特效首次处理的时刻与随机输入

〔观测〕[粒子时钟探针](../tools/particle_clock.py)只从冻结回放 `1783413739` 的 130 条记录中取地形 22 条、状态 5 条和特效 5 条。原始事件文本、次序和时标保留。Linux 原版执行 `0x514f20` 打开、`0x515dc0` 后端帧、22 个客户端模块、`0x4e2f80` 处理和 `0x4e1520` 绘制。代入时钟、哈希输入、线程随机字、场景与画布接口，数学函数用宿主 glibc。首检查点 510842，最后比较刻 511381。选择这个时刻为了同时观察三组圆，未确定[历史截图](16-client.md#117-实播障碍破坏)的实际时刻。

〔观测〕`0x4e32fe` 取整数 tick。`0x4e3397 → 0x3cb080` 按待处理顺序查特效。达到起始刻后在 `0x3cb184` 构造，再以经过的秒数步进。共 896 个 64 位随机字，顺序为灰烬 192、死亡 192、爆炸 160、死亡 192、爆炸 160。到比较刻时两组爆炸都已回收，灰烬相位为 6，两组死亡为 3，各 64 粒。此次三组在移动中都未撞到障碍。

〔逐位〕仅从帧表移除 `[511041, 511041+d)`，使死亡组 180493 第一次快进 `d/60` 秒。其他组的首次处理刻、539 次时钟递增、21 次实际绘制地形的时刻、随机字与最后绘图刻相同。用 `0x4eb585` 计位置更新，按组内索引逐一比较原版画布调用。不同的只有圆心坐标。

| 延后 tick 数 | 该组每粒累计移动次数 | 与基准相比改变的圆心 |
|---|---:|---:|
| 0、1、2 | 71 | 0 |
| 3 到 7 | 72 | 64 |
| 8、9、10 | 71 | 0 |

〔逐位〕延后 3 刻时，`0x4eb59e` 连加 30 次 `1/600` 得 `0x3fa9999999999995`，仍比目标 `0x3fa999999999999a` 小。`0x4eb62c` 进入第 31 步。延后 8 刻则在首次快进第 71 步转相。不能把循环改成固定的每刻十次。

〔逐位〕保持时间表不变，翻转所有随机字的低 11 位或只翻两组爆炸的第 62 位，三组圆心都不变。只翻首字第 62 位，1 个圆心变化。全部翻第 62 位，192 个圆心变化。位号从 0 起。〔未知〕录像没有保存这些随机字或逐帧调度，圆心差异也不能直接换算为像素差异。

〔逐位〕第二个模拟器运行优化玩家库的构造与步进。输入来自原版的中心、类型、时刻、时间差、随机字与当时的 600,000 字节障碍掩膜。基准、十组延后、四组改随机字共 15 例，75 次构造和 18,200 次步进后逐次比较组长、中心、三个计时字段和每粒前 41 字节。额外 9 种帧间隔只运行原版。范围不含玩家库整段回放、线程调度或 GPU 栅格化。

复跑沿用[§270](#270-粒子位置与障碍锁)的 `P` 和 `L`。最后两项使用已导入且带开发符号的 Godot 工程，检查实际引擎里的回调和绘制参数。

```bash
"$P" -B re/tools/particle_clock.py --check --full --player "$L"
"$P" -B re/tools/effect_process_scene.py --check --client client
"$P" -B re/tools/effect_scene.py --check --client client
```

## 272. 回放跳转时的时钟和状态

〔观测〕[Linux 2.0.60 对照](../tools/replay_injection_scope.py)各自构造真实的 22 模块客户端和回放播放器，排空 `Connecting`，固定时间，输入人工的 `GameStateInfo` 事件。两端都从样本建出检查点 `[2, 5, 7]`。普通帧和跳转的时间条件见[§31](#31-回放播放与检查点)。下表为进入远程事件处理器时的强引用数，包含模块表里的各一份。此时模块表已归还，派发临时增加一份弱引用。

| 路径 | 时钟 | 状态管理器 | 原版 Linux 调用顺序 |
|---|---:|---:|---|
| 普通帧 | 2 | 1 | `0x3d73bf` 取时钟，`0x3d7583` 写播放器 tick，`0x3d758b` 放下时钟 |
| 区间注入、单步、下一处 | 2 | 2 | `0x3d61e9 → 0x46aa50` 取时钟，`0x3d621b → 0x46be70` 取状态。下一处在注入后再取时钟检查暂停 |
| 首处、上一处 | 3 | 2 | `0x3d6a40`、`0x3d6bb0` 先取时钟设置计数，从头注入，回来后仍用外层时钟检查暂停 |

〔观测〕即使输入为空，`0x3d61a0` 也一直持有两个句柄，直到同步时基后才先释放状态（`0x3d66c0`）、再释放时钟（`0x3d66d0`）。持有期间按需借用。人为独占状态且不给事件可以正常返回。只移除状态模块则在 `graphwar_game_client.rs:152:49` 报缺模块，时钟也被独占时仍先报这一项。把整个模块表清空或独占，给一条 `Setup`，原版在写游标前就停止。

〔观测〕保留一个时钟读者，从 0 追到 2。给 tick 1 的 `WaitingForFunctions` 或不给事件，分别走事件内、尾段推进，两者均在 `graphwar_game_client.rs:140:22` 独占失败，此时时钟与状态计数为 (3, 2)。前者 `0x3d641a` 重新查时钟，失败位置 `139:41`、`139:86`、`140:22` 与 `0x518240` 相同。后者 `0x3d6622` 经槽 `0x9baf38` 调 `0x518240`。〔推断〕两段同源，复原端统一走 `GraphwarGameClient::tick`。Windows 的四个实参及两片 macOS 的具名入口也支持直接传客户端。

〔观测〕单步另跑原版根节点 `0x3a69b4..0x3a6a16` 和带视频的优化玩家库。后者由实际 `INode::process` 到注入的调用反查后端独占与释放之间的指令。六例包括暂停中有游标、tick 或游标加一回绕、缺客户端、缺播放器、两者都缺。前三例比对注入参数，后三例确认无注入且后端 608 字节未改。无视频构建只对照前两例已知参数下的注入，不含调用方。

〔观测〕以 `37402329` 时保存的无视频库作负对照（脚本固定 SHA-256）。28 项中 26 项至少一处差异。17 项正常结束的游标、两套 tick、时基、冻结、状态和队列结果均相同。仅清空和独占模块表两项有最终字段差异，5 项失败种类或源文件不同。旧库在派发前已放下管理器，上一处也没有外层时钟。

〔观测〕移除播放器的泛型注入适配层，开发构建按队列弱引用登记观察者，不为观察另取订阅号。两份新库分别匹配 52 项和 68 项，完整集含 32 项受控 panic，均在入口截停。比较播放器操作顺序、派发及计数写入时的句柄、最终字段、失败类型与源文件。〔未知〕未证明玩家可触发这些人为冲突。普通帧停在客户端处理前。这项检查不比较下游各订阅者内部的查表与借用指令。〔观测〕`empty-catch-up` 进入具名时钟查询的次数不同，原版弱引用查询 `0x46d040` 可直接增加强引用，不能只据独立入口次数判断多查了模块。

复跑沿用[§31.4](#314-复跑)的 Cargo 环境。另有旧库时可加 `--previous "$OLD"`。

```bash
P=.reference/venv/bin/python
D=$(mktemp -d)
cargo build --release --offline --locked -p gw2-rebuild --no-default-features --features player-build
cp "$CARGO_TARGET_DIR/release/libgw2_rebuild.so" "$D/player.so"
cargo build --release --offline --locked -p gw2-rebuild --features player-build
"$P" -B re/tools/replay_injection_scope.py --check --player "$D/player.so" \
    --video "$CARGO_TARGET_DIR/release/libgw2_rebuild.so" --trace
"$P" -B re/tools/replay_backend.py --check
```

## 273. 回放时钟的暂停与恢复

〔观测〕[Linux 受控借用](../tools/replay_injection_scope.py)在[§272](#272-回放跳转时的时钟和状态)的 68 项中占 34 项。分别让时钟空闲、已有读者或已有写者。没有事件时还比较这些样本中的时钟借用字序列。

- `pause`（`0x3d7270`）先读是否暂停，再按需独占。已有读者且已暂停时能返回。若有写者，第一步报 `graphwar_replay_player.rs:249:25`，已有读者且还在运行则报 `250:26`。上一处和下一处即使无目标也分两步，位置分别为 `166:25 / 167:26`、`181:25 / 182:26`。
- 首处即使缺检查点，也先独占写入计数 0。普通帧和 `is_paused` 只读时钟，已有写者分别在 `78:40` 和 `256:35` 失败。`toggle_pause`（`0x3d6080`）直接独占，有读者或写者都在 `244:22` 失败。
- 恢复时 `0x3d60d9..0x3d611f` 先把冻结时长加到时基，再清除冻结标记。初始时基落后 2 秒，已冻结 1,337,000,012 ns，恢复后时基落后 662,999,988 ns。观察可选时间的判别字，未假定清空后仍要改写秒字段。

〔观测〕[跨平台空区间](../tools/replay_empty_scope.py)替代时钟与状态的查询结果及当前时间，运行各发行库的区间注入、三个跳转、普通帧、暂停和查询。五份库各测运行与暂停两种起点，70 条轨迹一致。另做 10 次纳秒位型互换查询，仅运行 `is_paused`。未在非本平台的位型上计算时间。

| 原版 2.0.60 | 注入 | 时钟查询 | 状态查询 | 未冻结的纳秒字 |
|---|---|---|---|---|
| Linux | `0x3d61a0` | `0x46aa50` | `0x46be70` | `1000000000` |
| Android | `0x3d8d9c` | `0x4a0ab4` | `0x4a0094` | `1000000000` |
| Windows VA | `0x18018de90` | `0x180051460` | `0x18004fbf0` | `1000000000` |
| macOS Intel | `0x4f5b0` | `0x6fa40` | `0x70c20` | `0xffffffff` |
| macOS ARM | `0xf202c` | `0x23368` | `0x2498c` | `0xffffffff` |

〔观测〕本次 Linux 复原库也用 `0xffffffff`。〔推断〕差异来自 `Option<Instant>` 的布局，程序按 `is_paused()` 判断，不能将某一版的字面值当成跨平台格式。复跑需五份本地原件。

```bash
.reference/venv/bin/python -B re/tools/replay_empty_scope.py --check
```

## 274. 客户端补帧和待处理的机器人任务

〔观测〕Linux 2.0.60 的 [客户端帧循环](../tools/client_frame_clock.py)使用真实客户端、22 个模块和 69 个订阅。固定时钟、模拟同一线程的散列表种子并排空 Connecting 后，在一次调用内补 `n` 拍。下表不含回调内部的弱查询。

| 位置 | 次数 | 时钟强引用数与借用 |
|---|---|---|
| `0x518400` 内 `0x518434 → 0x46aa50` | 1 | 从表中取出外层引用，归还表的读借用 |
| 到期检查 `0x519450` | n + 1 | 2，逐次借写 |
| `0x518240` 内 `0x51826b → 0x46aa50` | n | 再取一次，`0x519840` 推进时为 3，独占 |
| `0x51849f → 0x3d3630` 派发 | n | 2，无借用。每次出队都在回调前归还队列 |

〔观测〕未到期时预置消息仍留在队列。返回 Setup 的 `GameStateInfo`（30）出队后没有额外的电脑玩家清理。用 7 号机器人接收 `TurnInfo(7, 101)`，只拦截线程启动。保留两端通道和未完成任务，注入 Setup 并推进一拍，再送同一条 TurnInfo。

| 条件 | 原版和修正后 | 旧发布库 `f9e61752…` |
|---|---|---|
| 普通 Setup | 随即取出 Tick | 中间多查一次机器人管理器并独占 |
| 管理器有读者 | Tick 订阅 60 在 `weak_caller.rs:17:28` 冲突 | 还没取出 Tick 就在根节点冲突 |
| 有未完成任务 | 只请求启动一次 | 任务被清空，共请求两次 |

〔观测〕20 组输入中旧库只有上述 3 组不符。修正后 20 组均匹配。比较阶段、队列、事件、引用变化和冲突类型，容许内联、行列号及 §276 单独记录的成对读借用写入差异。玩家构建从后端调用客户端自己的 `process`，开发构建的观测钩子另放在诊断层。〔未知〕这里只截到启动请求，未让工作线程交卷。

下列命令在仓库根生成带符号的 Linux 玩家库，§275–276 沿用同一环境。`client_frame_clock.py` 与 `bot_exit_receiver.py` 另可传 `--previous` 加旧库路径，校验固定 SHA-256 和预期反例。

```bash
export CARGO_HOME=$PWD/.reference/cargo-home CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
cargo build --release --offline --locked -p gw2-rebuild --no-default-features --features player-build
P=.reference/venv/bin/python
L="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
"$P" -B re/tools/client_frame_clock.py --check --player "$L" --trace
```

## 275. 断开连接与机器人任务的释放

〔观测〕Linux 的 [退出探针](../tools/bot_exit_receiver.py)从 `0x5147f0` 直接进入，另外执行六个根节点调用块，停在下一个独立动作之前。调用点是 `0x3a7d03 / 0x3b1861 / 0x3b2e8f / 0x3b335c / 0x3b4024 / 0x3b4197`，其中 `0x3b4024` 还覆盖带录像模块的战役和多人模式。

1. `0x51480b` 经 `0x9ba958 → 0x516370` 断线，先取连接处理器，执行 `0x4592d0`。断线前不查机器人管理器。
2. `0x514814` 调 `0x5215a0` 释放客户端。模块表释放机器人管理器的一份强引用。表是唯一持有者时，这一步就触发管理器析构。
3. `0x526cf0 → 0x47cfc0 → 0x480820` 释放任务。`0x48084a` 分离线程句柄，随后 `0x48087a → 0x404df0` 释放接收端。若外部还保留一份管理器 `Rc`，直到放下最后一份才发生这两步。额外的管理器读借用不妨碍停客。

〔观测〕本节初次核对时原版 27 组及复原端 15 组均符合各自的调用序列。复原端后续扩展至 21 组，见 §319。旧发布库的 15 组在断线前就试图清空任务，其中 5 组因读借用失败。把旧库作为修正后库传给 §274 和本节探针，两者均拒绝。另以[战役根节点](../tools/campaign_root.py)检查退出和返回 Setup 各 96 组，跟踪 `completed_level` 的实际存档判定、上帧状态和断线先于释放的顺序，未写玩家存档。

〔未知〕探针用合成句柄，不执行真实线程。复原端仍将未完成句柄交给宿主管理以便安全卸载。分离句柄、关闭接收端都无法证明求解线程已经结束。

```bash
"$P" -B re/tools/bot_exit_receiver.py --check --player "$L"
"$P" -B re/tools/campaign_root.py --check --player "$L"
```

## 276. 回放时钟与特效过期

〔观测〕[特效订阅探针](../tools/replay_tick_listener.py)接续 §272。由事件 44 加入特效，使用同一线程的三个散列种子 4、77、1，订阅 54 在六个回调中分别排第一、第五和第六。每侧共 558 次回调，99 次进入特效处理，其中 81 次返回，18 次在借用冲突处截停。

| 入口或条件 | Linux 2.0.60 观测 |
|---|---|
| 帧处理已有时钟读者 | 仍派发两条，事件留待处理。区间追赶则在首个客户端写借用失败 |
| 入口已有写者 | 帧和区间分别在 `graphwar_replay_player.rs:78:40` 与 `234:28` 失败 |
| 只在特效回调模拟写者或读者数饱和 | `0x519d95 → 0x46d040` 弱查时钟，`0x519db5 → 0x519f0a` 在 `graphwar_effect_manager.rs:104:41` 失败，空表也未读表长 |
| 只在特效回调加入读者或把读者数设到上限减一 | 正常过期。24 项输入经三拍剩 22、21、20 项 |

〔观测〕18 组帧、42 组空区间追赶和 21 组迟到输入共 81 组，包含 42 组预期冲突。两端的订阅次序、两级队列、回放游标、过期结果、冲突文件与类型相符。〔逐位〕每个留存 ID 的 21 字节有效数据一致。

〔观测〕该批留下两项指令差异，后续复查见[§287](#287-特效过期时读取几次时钟)。原版在冲突检查后读表长，非空时于 `0x519dd4` 只取一次 tick。此批复原库 `b81a8fdd…` 的 27 组成功追赶出现额外一对借用字写入，其中 18 组另有 tick 取值次数差异。24 项的三拍分别读 24、22、21 次。〔未知〕未区分源码临时变量和编译器循环外提的影响。人为冲突也不代表正常游玩中可达。

```bash
"$P" -B re/tools/replay_tick_listener.py --check --player "$L" --trace
```

## 277. 不同平台如何处理返回准备页

〔观测〕§274–275 的 Linux 结果另用[桌面端](../tools/client_frame_desktop.py)与 [Android](../tools/client_frame_android.py)的 2.0.60 发行库复测。地址为十六进制，Windows 使用 RVA，macOS 使用各切片的 VA。

| 平台 | 客户端帧 | 停止客户端 |
|---|---|---|
| macOS Intel | `90e80` 构造，`91a20` 处理 | `306a0` |
| macOS ARM | `b9bb4` 构造，`ba96c` 处理 | `148b14` |
| Windows x64 | `1325d0` 构造，`133390` 处理 | `12e440` |
| Android ARM64 | `409c70` 构造，`40ac00` 处理 | `406ba4` |

〔观测〕三个桌面端各 21 组帧、12 组直接停客。各有 18 组不同帧输入与 Linux 交叉核查。重复 TurnInfo 只启动一次。连接处理器已有读者时，断线在原版 `graphwar_game_client.rs:118:57` 失败。持有机器人管理器的读借用则可正常停客。〔逐位〕模拟发送成功时的 58 字节断线帧和 Linux 夹具相同。〔观测〕第一次写入失败时也会关流并重置连接。

〔观测〕Android 的 18 组覆盖到期、根节点切屏、移除和断线。根节点 `0x39d9d8` 读本帧结束时的状态，`0x39d9fc` 与上次记录比较，`0x39f12c` 才写回。战役在 `0x39e6ec` 检查上次是否为 EndingGame。只有跨帧观察到 EndingGame → Setup，才会经 `0x39e710 / 0x39e738` 停客停服。两条状态在一帧内先后出队，前一帧仍为等待时，任务保留。多人模式的两种时序均保留。另移除 8 号不影响 7 号任务，移除 7 号才在 `0x4b0128 → 0x3c1908` 析构。

〔未知〕以上均使用 Unicorn 控制输入、时间和线程句柄，未测系统调度。桌面探针接受下列两份只跑 Linux 原版生成的日志，校验摘要后才进行跨平台比对。

```bash
P=.reference/venv/bin/python
T=$(mktemp -d)
"$P" -B re/tools/client_frame_clock.py --check --trace > "$T/frame.log"
"$P" -B re/tools/bot_exit_receiver.py --check > "$T/exit.log"
"$P" -B re/tools/client_frame_desktop.py --check --frame-log "$T/frame.log" --stop-log "$T/exit.log"
"$P" -B re/tools/client_frame_android.py --check
```

## 278. 跨局的机器人结果

〔观测〕[原版客户端和房间](../tools/bot_setup_delivery.py)分别运行在两个 Linux 来宾。第 11 拍启动普通模式搜索，真实执行 53 次评分，10 项结果在 `0x47a436` 发送前暂停，接收端保留。首局在第 4165 拍返回 Setup。下表中“放行”表示恢复工作线程，不代表服务器已收包。

| 操作 | 放行拍 | 观测 |
|---|---|---|
| 留在准备页 | 4165 | 客户端 4166 拍发出更新和开火，服务器 4167 拍在状态 1 忽略 |
| 4166 拍同时发开局和结果 | 4165 | 先开局，状态变为 2 后收到的旧解生效 |
| 4166 拍开局，下一拍收回结果 | 4166 | 旧结果生效 |
| 新一局 TurnInfo 已到，本地仍忙 | 4167 | 跳过新任务，4168 拍取到原向量，服务器 4169 拍接收 `0.00`，待交士兵从 91、95 变为 91 |

〔观测〕另将两次上行并到同一服务器拍 4168，保留各自写入顺序。`0x3dee00` 按序分派。开局、更新、开火（31、34、32）的入口状态依次为 1、2、2。先更新、开火再开局则三次均为 1。`0x475f6c / 0x4754c9` 分别检查更新、开火时的状态。〔逐位〕两组对应的那一拍下行去掉生效组多出的 114 字节回复，其余 4,534 字节相同。

〔逐位〕[复原库对照](../tools/bot_setup_delivery_player.py)在上述六种延迟下逐拍比对原版。每组 4,171 拍的上行、下行和本地新写入报文一致。〔观测〕每拍双方状态、客户端时钟、分派顺序和等待名单相符。另测正常交卷至第 13 拍。固定旧库 `f9e61752…` 只通过正常路径，在六个延迟样本都于返回 Setup 时关闭接收端。探针可传 `--previous` 复核旧行为。

〔观测〕原版共测 12 组，另含晚启动、散列线程状态和时钟对照。普通搜索第一次查预算时，恰好 25 秒仍继续，多 1 ns 则发空向量。后一组在 `0x478e84 → 0x925410` 解包首项失败，原版位置 `221:72`。混用墙钟与单调时钟也会人为产生空向量。〔未知〕这些是受控时序。只捕获第二次启动，不运行第二份求解，也未测真机发生率。

沿用 §274 的发布库与环境。`--live-reference` 每组重新执行原版，不依赖外部逐帧日志。

```bash
"$P" -B re/tools/bot_setup_delivery.py --check
"$P" -B re/tools/bot_setup_delivery_player.py --player "$L" --check --trace --live-reference
```

## 279. 联机房的结算和第二次挖洞

〔观测〕[原版](../tools/result_authority.py)与[复原端](../tools/result_authority_player.py)都驱动一个服务端和两个独立客户端。三方都在 `0x4758b0` 处理完最后一个待算士兵后，本地排入 `FunctionsCalculated`（38），原版返回点 `0x475973`。只有两个客户端各上行一条 38。服务端没有下发 38。

〔观测〕服务端 `0x3dee00` 第一次处理 38 后，等待名单只剩另一条连接，状态仍为 4。第二次处理时，`0x3e1688 → 0x472470` 在空名单、状态 4 下进入 `execute_results`。在回调内部排入 42 和 44，`0x472faf` 返回时为状态 5。推迟第二端确认，结算从第 9 拍推迟到第 11 拍。两台客户端均未进入这个结算入口。

〔观测〕每台客户端只收到一条 `DestroyObstacle`（41）。若收包时 `0x3e2ecd` 仍有同一待办，`0x3e2f6f / 0x3e2f7e / 0x3e2f8d` 比较圆心和半径，命中跳过，稍后由到期任务挖一次。若先处理到期任务，收到 41 时待办已空，客户端再挖一次。同一拍的回调顺序也能导致差别。

| 输入 | 到期拍 | 服务端、两端各自挖洞次数 | 双向帧数 | 含帧头字节数 |
|---|---:|---|---:|---:|
| 初始 | 86 | 1、2、1 | 239 | 15,284 |
| 交换顺序 | 86 | 1、1、2 | 239 | 15,284 |
| 推迟第二端 | 88 | 1、2、2 | 239 | 15,284 |
| 更换发射方和种子 | 138 | 1、2、1 | 259 | 16,970 |

〔逐位〕无视频和含视频发布库分别与 Linux 对照，每库四组共 976 帧、62,822 字节。逐次核对 17 次挖洞入口和返回的 34 对掩码，另核对 36 对拍末掩码，每份 600,000 字节。前三组再次挖洞改变 22 字节，第四组改变 26 字节。所有变化都小于 255，按原版 `0x3f1697 / 0x3f169b` 测出的空实翻转为零。〔未知〕未覆盖其他弹道、实网延时或共享进程内的随机状态。

```bash
"$P" -B re/tools/result_authority.py --check
"$P" -B re/tools/result_authority_player.py --check --player "$L" --trace --extra
"$P" -B re/tools/result_authority_negative.py --player "$L"
```

## 280. 模块查询的失败位置

〔观测〕在 Linux x86-64、Android arm64 和 macOS 两个架构分别执行 294 次原版调用。每份映像各有 25 个注册、23 个强容器查询和 20 个弱容器查询的独立实现。另有两个客户端包装器，分别取得时钟与录制器。此处按编译产物的入口计数，同一泛型的多个实例不能算成多个源码函数。

〔观测〕Linux 以时钟为例。`0x46d040` 升级弱引用、取得容器的共享借用，`0x46d0a7` 散列查询。在 `0x46d15f / 0x46d18d` 克隆模块并核验类型。类型错误会退掉克隆，和缺项一样返回 `None`。返回前在 `0x46d1d2 / 0x46d1db` 依次归还容器读借用和临时强引用。模块本身被独占仍能取得句柄，容器被独占则在原版 `graphwar_module_container.rs:30:28` 失败。

〔观测〕四端的弱查询体内都有查表和核验类型的指令。按直接目标、外跳和可解析的间接槽检查，再跟到虚表第四槽的 `Any::type_id`，未见它们进入那 23 个强查询入口。阳性对照包括 Linux 槽 `0x9bac98 → 0x3c2530` 以及实际进入强查询的两个客户端包装器。〔未知〕源码是否复用了编译时已内联的强查询方法。

〔观测〕Linux 扫到 194 处直接调用。分别从调用点进入，传空表、过期弱引用或 `Weak::new()`。582 次均由调用者进入 `0x925410`，对应 193 个源码位置。`0x46fb7d` 和 `0x46fca1` 在两队分支调用 `0x46e7a0`，位置同为 `graphwar_turn_manager.rs:231:105`。关卡查询 `0x466e20` 还须还原调用前装入 R15 的位置指针。这些是合成失败切片，未证明正常对局会丢失模块，也未逐一验证复原库的全部 194 处。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/module_cases.py --trace
"$P" -B re/tools/module_weak_callers.py
```

## 281. 注册期间的引用和房间快照

〔观测〕四份 2.0.60 映像各对 25 种模块做首次注册、替换为另一个对象、同一对象再注册。以 Linux 时钟为例，`0x46981a` 克隆入参，`0x46983a` 插入，`0x46984e` 释放旧项，`0x469863` 再释放入参。同一指针重装也有 +1、−1、−1 三次写。复原端现在保留传入的 `Rc` 直至旧项退出。

〔观测〕Linux 本地和远端客户端在注册期均插入 23 项，含录制器。连接、本地玩家、录制器分别从 `0x5178a5 / 0x5178e4 / 0x515624` 起独占容器，覆盖构造与插入。服务端 `0x4504c2` 开始的独占也覆盖 `0x4506a4` 的绑定调用。每项插入后归还借用。下表只数装配时的订阅，绑定使用替身，端口通知前停止。

| 样本 | 插入时新对象的强引用数 | 订阅时独占容器 | 绑定时的容器借用字、原始弱计数 |
|---|---|---|---|
| Linux 原版和修后客户端 | 23 次均 2 | 101/101 | 无 |
| Android 原版客户端，止于录制器前 | 22 次均 2 | 69/69 | 无 |
| Linux 原版和修后服务端 | 20 次均 2 | 79/79 | −1、2 |
| 旧客户端 `c36c6e3e`（库摘要前缀） | 23 次均 1 | 72/101 | 无 |
| 同一旧库服务端 | 20 次均 1 | 0/79 | 0、3 |

〔观测〕人为再次进入 Linux `0x515611` 的录制器注册片段。旧录制器强计数归零的瞬间，新对象已在槽内，原版 `0x469cae` 与修后库均为强 2、原始弱 34，旧库为 1、34。三者返回时均为旧项 0、32 和新项 1、34，表长仍为 23，订阅从 101 增至 133。仅在返回后检查计数会漏掉差异。

〔观测〕服务端线程的 13 个取模块调用点、房间更新回调 `0x44e8f0` 的 5 个调用点，传空表均在各自调用处解包失败。正常启动在 `0x451a57 / 0x451a5e` 读端口、释放连接句柄，`0x451a6e` 才归还容器读借用。回调依次查状态、玩家、连接、模式和回合，五次各自借还容器，前一个模块的读借用在下次查找前结束。五个句柄一起跨过两把锁的加锁与解锁，再逆序释放。此处使用真实管理器和替代的共享状态，另行核实锁异常和各字段的写入时点。

〔观测〕调试库中，服务端最初两次散列取号的模糊栈有时只含一个标准库线程局部帧。`hashmap_order_static.py` 通过完整符号在 `GraphwarEventHandler::new` 和 `GraphwarModuleContainer::new` 入口记录实际构造者。两次取号仍逐项核对次序。玩家库继续用优化后的写入点单独核对。

本节和下节使用保留符号的 Linux 玩家库。`--baseline` 仅供另存的旧样本，不能用它验收新库。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
cargo build --release --offline --locked -p gw2-rebuild --no-default-features --features player-build
L="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
P=.reference/venv/bin/python
"$P" -B re/tools/module_registration.py --player "$L" --trace
"$P" -B re/tools/module_replace_recorder.py --player "$L"
"$P" -B re/tools/module_server_lookup.py --player "$L"
```

## 282. 状态机的初始事件与查询时点

〔观测〕Linux 和 Android 构造器在初始状态事件 30 入队后才登记七个订阅。见 Linux `0x477c23 / 0x477c29 / 0x477c33 / 0x477c92` 与 Android `0x4adec4 / 0x4adf34`。预先读借用事件队列，客户端和服务端角色均在原版 `graphwar_game_state_manager.rs:256:26` 失败，此时没有订阅。旧实现先登记，因而在相同冲突下已留下七项。

〔观测〕在状态机函数范围内找到 Linux 83、Android 85 个弱查询调用点。两端各有 5 处来自内联的回合初始化。Android 的胜负分支与移除向量分支各多一条互斥路径，共用原版 `905:105` 和 `1064:119`。按源码位置归并后，状态机本身在 27 个方法中有 78 处查询，涉及 15 种类型。两端各做 104 组、172 个观察点，成功路径以指定模块句柄供查询，三个大转换在入口截停。失败切片实际进入弱查询，在异常入口停止。

- 〔观测〕`set_state` 先写状态并发布 30，再按值 2 或 4 分别从 `0x4781a7 / 0x478163` 查询回合。空弱引用的失败位置是 `223:113` 和 `230:113`。替换待发列表时，释放旧向量仍持有回合读借用。原版两条位置可区分，修后去掉了统一报错的查询包装。
- 〔观测〕等待函数时，`0x4709d3` 归还回合读借用。达到期限，`0x4709ec` 调 `fire_functions` 时仍持有回合句柄，`0x4709f6` 才释放。回合结束安排返回准备室时，先写时刻再还时钟句柄，见 `0x475c21–0x475c60`。
- 〔观测〕断线处理在 `0x477579 / 0x477671` 两次查玩家。后一个句柄跨过移除事件 14，在 `0x4777e0` 释放。前一个跨过同步结算和事件 73，至 `0x477960` 才释放。以一份常驻引用起步，两个 14、结算入口、73 所见强计数为 3、3、2、2，四处都未借读玩家表。

〔观测〕另用 Linux 原版和复原玩家库逐项比较 13 组状态、事件、借用和强引用轨迹，含四组受控失败。旧玩家库 `b81a8fdd`（摘要前缀）有九组差异，修后这 13 组一致。〔未知〕指令和位置能约束失败边界，无法区分原作者使用了直接表达式、宏或传递调用位置的包装。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/module_state_lookups.py --check --trace
"$P" -B re/tools/state_scope_player.py --check --player "$L" --trace
```

## 283. 机器人启动通道与收件顺序

〔观测〕接续 §280，在完整注册表中对十个调用点依次注入类型不符和已被独占的模块。Linux 原版的类型不符都在各自的调用点解包失败，写占则在随后的共享借用处失败。路径覆盖录制器、历史、设置函数和机器人的七次查询。这里只执行到失败入口，未执行栈展开。

- `0x3d500e` 查时钟。录制器在 `0x3d50ea` 写长度，`0x3d5145` 释放时钟句柄。空弱引用哨兵直接跳过查询。
- `0x3f0e83` 查士兵。无修正文本时不查，查不到玩家时不写。命中时 `0x3f0fc2` 写历史长度，`0x3f0fc6 / 0x3f0fcf` 再归还借用与句柄。错误事件进入 `explicit panic`。
- `0x455e5e` 查时钟。设置函数时 `0x456117` 加锁，`0x4562fc–0x456395` 借用队列并入队，`0x4563c8` 解锁，`0x4563d4` 释放时钟句柄。
- `0x479520` 先确定这是空闲机器人。在 `0x4796bd` 分配结果通道后，`0x47971f–0x479ac6` 依次查障碍、位置、生命、回合、函数、队伍和模式。障碍数据的锁在查询位置前已释放。玩家缺失或任务未完成时既不分配通道，也不查这些模块。错误事件在解包前报错。

〔观测〕Linux `0x4785f0` 非阻塞取结果。首次收到种群时留下首项副本，已有记录时由士兵记录接收种群。`0x478cf8 / 0x478d31` 分两次借还队列，先写请求 34 再写 32。`0x478d44` 只取走内部线程句柄，`0x478d72` 等待时，外层任务仍存在。首次返回的临时种群在等待后释放，接着释放接收端，`0x47864f` 才清空任务。

〔逐位〕人工令等待线程返回错误，两侧均已入队 34 和 32，报错文本为 `Failed to join computer player thread.`。原版位置 `graphwar_computer_player_manager.rs:248:48`。〔观测〕六组条件覆盖空闲、未收到、首次返回、已有种群、无句柄和等待失败。使用真实队列及回调，模拟线程创建和等待。旧库 `b81a8fdd` 在两次请求间一直持有队列，并在等待前清空任务。玩家离房和返回准备页的区别见 §275、§278。

〔观测〕再单独注入一条移除或登记消息，交换它与第二次搜索发送的先后，等二者都完成再让接收者取件。共八组，原版与复原库一致。

- 只移除士兵 101。`0x47a5f8` 比较玩家键，玩家 7 的任务和旧胜者都还在。发送仍成功，下一拍会提交。再给同一士兵派任务，工作线程收到两项种群和 `through_obstacles=true`。
- 移除玩家 7，`0x47a5a9 → 0x480820 → 0x404df0` 关闭接收端。用同一 ID 发 `BotAdded` 时，无论保留等级 3 还是升到 1000，`0x4790a0` 替换旧记录，`0x4790ba / 0x4790c4 / 0x4790ce` 释放任务和士兵表。若先发则丢弃未取的结果，若后发则返回 `SendError(Vec)`，均未提交。重新登记后从空种群和 `through_obstacles=false` 开始。

〔逐位〕只在同一客体内比较指针。发送失败退回的向量头 24 字节、两项内容 96 字节未变。复用时核对同一缓冲区和内容。〔未知〕未证明正常服务端会同 ID 重发 `BotAdded`，未按实时时间调度线程。

本节至 §285 均从仓库根使用保留符号的 Linux 玩家库，以下命令先构建它。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
cargo build --release --offline --locked -p gw2-rebuild --no-default-features --features player-build
L="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
P=.reference/venv/bin/python
"$P" -B re/tools/bot_module_lookups.py --player "$L"
"$P" -B re/tools/bot_result_order.py --check --player "$L" --trace
"$P" -B re/tools/bot_result_pending.py --check --player "$L"
```

## 284. 搜索的首次读钟与随机数消耗

〔观测〕在同一个 Unicorn 客体内隔离取名与工作线程的 TLS。执行 Linux `0x438780 → 0x47a300 → 0x51eb90` 及两路搜索、评分、排序和交付。首次取线程随机数句柄经 `0x9bb290 → 0x750180`，冷启动 `0x74fc20` 请求 32 字节。此前如果在工作线程入口就取句柄，会把这笔时间移到搜索计时前。

| 场景 | 原版首次取种与搜索时间线 |
|---|---|
| 普通模式 | `0x51b71e` 开始计时，`0x51b7cd` 检查代首。未进入首代时不取种。空种群实际生成候选才需要随机数。已有父代且无需变异的样本全程未取种 |
| 微分方程，函数表无此士兵 | `0x51d10c` 查表，`0x51d185` 随机补式早于 `0x51d318` 开始计时。零代也需要取种 |
| 微分方程，已有记录，含空式 | 跳过补式。零代或 `0x51d396` 首检已超时均未取种。受测两槽样本先评分当前式，第二槽才取种 |

〔观测〕普通和微分方程共 22 组固定时钟输入。旧库 `b81a8fdd` 在其中 13 组多取了种子，8 组多消耗一个 32 位字。后一项来自只需要低半字时提前取出整个 64 位数。只延迟取种仍会留下这八处差异。另一候选按需取数，在正态拒绝采样时却为每次重试重新取得句柄。原版 `0x4ef04e` 取得一次，`0x4ef063` 调 `0x4625b0`，`0x4ef073` 归还。现在线程按请求位宽取数，一次正态采样复用同一份句柄。输入回放继续使用低位在前的字流。

〔观测〕另用七组模拟耗时分离两个问题。两端由事件建档，玩家 7、士兵 101、微分方程、现有函数 `3+3`、3 代、10 槽，种子字节均为 `03`。每代首次粗评按指定耗时计费。下列是两次控制实验中的边界点。

| 人为规定的开销 | 原版第二次代首检查和提交 | 受影响的中间实现 |
|---|---|---|
| 每代 25 秒，首次取种 1 ns | 25 秒加 1 ns，1 代 11 次评分，`6.00` | 提前取种使检查恰好为 25 秒，2 代 22 次评分，`-0.29` |
| 每代 25 秒减 177 ns，每取一次句柄 1 ns | 177 次，恰好 25 秒，提交 `-0.29` | 重试时重复取句柄共 181 次，超过 4 ns，提交 `6.00` |

〔逐位〕修后对照 29 组的评分记录、返回种群和已发请求未见差异。〔观测〕同时核对首次取种位置、实际消耗的随机字数、取句柄次数及计时顺序。首次读钟在搜索内，移除了旧工作线程入口的额外读数。空结果只测到发送成功。〔未知〕人工成本用于区分控制流，不能推导真实系统调用延迟、自然发生频率或每局代数。

```bash
"$P" -B re/tools/bot_worker_entropy.py --check --player "$L"
```

## 285. 房间快照的写入和锁异常

〔观测〕在 §281 的五个句柄仍被持有时，Linux 原版 `0x44e8f0` 先锁更新标志并置位，再锁房间信息。`0x44ec01 / 0x44ec09` 写状态和人数后，`0x44ec1e` 才解析 `::1`，随后写端口。两把锁在 `0x44ece9 / 0x44ed0d` 逆序释放。原件从九个实际订阅回调中获取捕获环境。复原库使用实际管理器和两份合成共享状态。

〔观测〕预置第一把锁或第二把锁的中毒标志，分别在 `0x44ef1e / 0x44ef93` 走 `Result::unwrap` 的报错入口。只在地址解析器入口将三个输入字节换为 `bad`，`0x44efc3` 同样报错，人数已写入，端口尚未写入。原始位置为 `283:66 / 286:50 / 290:63`。旧库 `0958b22f` 过早解析地址，三条失败消息也不同。

〔观测〕只将玩家表长度字改为 `2^32 + 7`，原版 `0x44ea4d` 取低 32 位写入 7，旧库饱和到 `u32::MAX`。修后正常路径和四组干预的观测序列均一致。〔未知〕未证明正常对局会触发这些异常。不会创建超大玩家表，也没有测试异常展开。

```bash
"$P" -B re/tools/module_room_snapshot.py --check --player "$L"
```

## 286. 用前一窗口的爆炸坐标筛选开局分支

〔观测〕另做一次允许历史结果反馈的离线实验。§165.2 的固定整局规则仍按 **1010/1080** 和 **1032/1080** 计分。这里沿用相同的开局、移除和出手投影，枚举 287 个开局的 2,758 个整局坐标组合。每个分支只按自己的预测更新弹坑、死亡和延迟状态。每份录像单独初始化候选池。

〔观测〕在每次 `CalculatingResults` 处冻结选择。除 §165.1 允许的输入外，每次只新增上一窗口从 `CalculatingResults` 到 `ExecutingResults` 之间的 `EffectInfo/ExplosionEffect` 坐标。按出现顺序比较 `pos_x`、`pos_y` 的十进制原文，只保留池内上一批预测与之完全相符的分支。1,089 次请求中有 802 次存在前窗，共读入 916 对历史坐标。事后核对，这 802 次前窗的闭合 tick 均早于当批计算。筛选规则不使用时钟、修正文、录制末点或当批结果。整局各分支预先独立复算，选择时只比较已结束的窗口。

〔观测〕边界按文件顺序定义。评分时再检查 1,290 发的最后一条输入原文，284 发的时间戳早于计算，1,005 发与计算同刻，还有 1 发更晚但文件里排在计算之前，且更早已有相同原文。这不能推广为在每位玩家按下发射前就能拿到相同的输入。

〔推断〕假定每个分量的支持数可以相乘。按乘积从高到低排列整局分支，并列时按实体号升序，逐个比较横轴、纵轴上距接收值的距离，再比较数值，均优先取小者。`forced` 仅当所有剩余分支对本批全部射手的起点组合一致时，才取其中排名最高的分支，否则取 §165.2 的原加权分支。`survivor` 在池非空时始终取池内排名最高的分支。空池保持为空，两种规则都回退至原加权分支。

〔观测〕[匿名汇总](../fixtures/prefire_history.json)沿用 401 份冻结录像，排除 8 个完整空窗口和 1 个不完整尾窗。282 局的 1,080 批、1,290 发中，两种规则各命中 **1054/1080**。相对原加权规则，各新增 22 批、丢失 0 批、仍错 26 批。增益集中在 4 局，单局最多 9 批。整局全中仍为 **257/282**。

| 本批全部射手的起点组合数 | 批数 | 原加权命中 | `forced` 命中 | `survivor` 命中 |
|---|---:|---:|---:|---:|
| 唯一，筛选后仍唯一 | 887 | 886 | 886 | 886 |
| 唯一，筛选后空池 | 2 | 2 | 2 | 2 |
| 多解，筛选后唯一 | 71 | 49 | 71 | 71 |
| 多解，筛选后数量不变 | 120 | 95 | 95 | 95 |

〔逐位〕先固定所有决策，再通过 `prefire --grade` 评分。两组原基线的逐批判定摘要与 §165.2 一致。1,089 个截点分别截去后缀或污染后续结果，当前决策均未改变。换成合成后缀时另查截至当前的输入摘要和前窗坐标。相对原加权规则，有 87 个截点至少一种规则改选了整局分支，其中两种规则各改变了 25 批的射手起点和 22 批的输出。对这 87 个截点分别重启预测进程，只给到当批的请求。合计重跑 1,741 回合、1,823 发，屏蔽绝对 `effect_id` 后各批预测报文一致。关闭反馈或将历史坐标换成原加权分支自身的预测，两种规则均逐批回到原加权选择。将历史实录改为按 f64 位型或无序多重集比较，逐批候选池也未变化。

### 286.1. 保存位置时丢失的信息

〔观测〕从[开局位置](../fixtures/prefire_positions.json)单独核对候选能否用录像字面量区分。287 个开局、1,588 个实体的 3,176 个分量中，244 个横轴和 38 个纵轴各有两解，涉及 280 个实体。多解分量都有重复记录，没有见到同值异写。按实体分别组合横纵轴，共 1,872 个候选位置，与整局组合数的单位不同。

〔逐位〕用原版 Linux `0x504500` 编码每个合成 `PosInfo`。对同一实体，其候选的发送字节两两不同。1,872 个事件中，565 个与冻结件的对应事件字节不同。经 `0x5041b0` 解码再编码，所有候选都等于对应实体开局最后一条位置事件。另把这些发送事件交给原版接收与录制链，每 128 个事件保存一次，解压后的完整 `PosInfo` 事件仍逐字节相同。只比事件，合成时刻固定为 1，省略实际文件写入。

〔逐位〕横纵轴各取一个只有该轴多解的实体。取该轴候选中最大的有效 53 位整数，另轴取最小值。在原版 `0x465a70` 的空地放置中，把前者加一。两次均只有被改轴的发送字面量、接收位型和录像字面量发生变化。〔推断〕同场解码前报文可能区分这些候选。〔未知〕原局报文、实际取种和拒绝采样。

### 286.2. 实验范围与复核

〔未知〕尚无独立留出集，未核验真实在线环境能否在同一截点取得等价输入。该实验不能确定隐藏开局坐标、原始随机输入、实际平台或数学库。三轴护栏不变。

沿用[§165.3](#1653-原版两端复查)的构建环境和宿主数学库，结算顺序限定为 `sample`。使用带 `trial` 的 `prefire`，每次请求提供整局开场及一个从零开始的编号。按实体号升序、先横后纵，对每个分量依次取模和整除。`--matrix` 可另指向支持该请求的预测器，用于保留旧版 `--baseline`。

```bash
unset LD_PRELOAD GW2_SETTLE_ORDER
python3 re/tools/test_prefire_history.py
cargo test --offline --example prefire
cargo build --release --offline --example prefire
B="$CARGO_TARGET_DIR/release/examples/prefire"
python3 re/tools/prefire_history.py --baseline "$B" --check
.reference/venv/bin/python -B re/tools/prefire_positions.py --binary "$B" --check
```

### 286.3. 在原版房间与接收端重算两个分支

〔逐位〕改变起点的 25 批及其前缀，去重后在原版两端执行 182 次。所比字段与替身范围见 [§312.1](#3121-在原版房间与接收端重算两个分支)。

### 286.4. 固定射手起点后还有哪些分支可区分

〔观测〕当批全部射手起点固定后，523 个可比组均未见当批预测报文不同，126 组的先前报文有别。分组口径见 [§312.2](#3122-固定射手起点后还有哪些分支可区分)，26 批剩余差异见 [§313–315](#313-筛选后仍有多个射手起点的批次)。

## 287. 特效过期时读取几次时钟

〔观测〕Linux 2.0.60 的监听器先检查时钟能否共享借用（`0x519db5`），再看特效表长（`0x519dc3`）。空表也能触发借用冲突。非空时于 `0x519dd4` 读一次当前刻，`0x519e6c` 附近逐项淘汰过期记录。复原端把取值与后续遍历分开。只把取值移到循环前、仍拿着借用遍历的对照库，读数正确，仍有额外的借用字写入。

〔观测〕[监听器探针](../tools/replay_tick_listener.py)在 §276 的三组置乱种子上加入「第一次追赶就清空表，再追两刻」的 21 组。现在共 102 组，含 54 次预期冲突。核对 132 次进入特效监听器的访问记录。旧库、对照库与修改后的库用同一批合成输入。

| Linux x86-64 | 当前刻读取 | 时钟借用字写入 |
| --- | ---: | ---: |
| 原版 | 63 | 0 |
| `129a7ba0` | 720 | 216 |
| 先取值但保留借用 | 63 | 216 |
| 取出刻值即结束借用 | 63 | 0 |

〔逐位〕本批留存项每个 ID 的 21 字节有效数据相同。〔观测〕读取、计数变化及遍历次序的受监视记录也相同。〔未知〕无法反推作者是否写了局部变量。这里的空表跳读和省略借用计数写入均限于所测优化产物。

下文从仓库根执行。保存两种未剥离符号的玩家库，避免第二次构建覆盖第一次。`CARGO_TARGET_DIR` 为本工作区专用的绝对路径。

```bash
P="$PWD/.reference/venv/bin/python"
D=$(mktemp -d)
L="$D/novideo.so"
V="$D/video.so"
cargo build --release --offline --locked -p gw2-rebuild --no-default-features --features player-build
cp "$CARGO_TARGET_DIR/release/libgw2_rebuild.so" "$L"
cargo build --release --offline --locked -p gw2-rebuild --features player-build
cp "$CARGO_TARGET_DIR/release/libgw2_rebuild.so" "$V"
"$P" -B re/tools/replay_tick_listener.py --check --player "$L" --strict-clock --drain
```

## 288. 回放末尾连续后退

〔观测〕冻结样本 `1793897386` 有 77 条事件，检查点为 126、263、314。原版 `0x3d6c13` 使用播放器已处理的刻数。在客户端时钟刚走到 315 时，播放器可以仍停在 314。用相同经过时间改变点按与处理帧的先后，[命令探针](../tools/replay_seek_tail.py)核对了两端 5 条路径的 73 个边界。

| 第一次后退前的播放器 / 时钟 | 第一次后退到 | 下一帧 | 再后退到 |
| --- | ---: | --- | ---: |
| 314 / 314 | 263 | 执行结算 | 126 |
| 314 / 315 | 263 | 执行结算 | 126 |
| 315 / 315 | 314 | 重新注入末两条事件，进入结束状态 | 263 |

〔观测〕`0x3d6c3c..0x3d6c59` 在相等时也向右搜索。人工把检查点表改为 `[1,2,2,3]`，从 2 后退，原版取 2，旧库按小于 2 的前缀长度取 1。复原端现用精确命中的下标或插入点，再饱和减一。正常构造会去重，没有证据表明重复事件会产生这种重复表。

```bash
"$P" -B re/tools/replay_seek_tail.py --check --player "$L"
```

## 289. 断线后的片段保存与退出

〔观测〕[命令对照](../tools/replay_clip_disconnect.py)让原版和复原端播放 `1784121825` 的 205 条事件。开始与两次前进后的时刻、游标、状态分别为 `(83649,178,5)`、`(83873,181,5)` 和 `(86581,204,7)`。原版从 `0x3a6b74` 读取断线状态，依次断开、释放客户端和播放器，画面仍在播放页。

- 〔观测〕此时按保存片段，`0x3b1c7c → 0x3b42b3` 跳过目标更新和清理。新写入器和原来的目标刻均保留。旧复原库 `129a7ba0` 当场释放写入器并重新启用按钮。
- 〔观测〕只在内存中把末条状态换成 `EndingGame`，游标与时刻不变，客户端仍在。找不到后续片段时，`0x3b42ba` 路径当场释放写入器并重新启用按钮。两项操作期间仍持有时钟强引用和后端独占借用。先释放时钟，再解除独占。
- 〔观测〕录制帧取时钟时，片段 `0x3a6914` 和摘要 `0x3a64f6` 都独占后端。有客户端时读测试刻 777，无客户端时取 0，另测入口已有读者或写者。冲突拦截点分别对应 `graphwar_root_node.rs:1078:66` 和 `1004:74`。
- 〔观测〕本节初测时复原端的命令探针直接调用停止钩子、模拟写入器及前次目标。当时的 `with_video_target` 还临时克隆一次后端强引用。后续借用复核见 §351，执行完整启动和图像归还的范围见 §398。

〔观测〕[场景对照](../tools/replay_clip_exit_scene.py)另用 Godot 4.7.2、Xvfb、768×464 视口，模拟实际点击前进、保存和退出。以下帧号按探针计。从创建写入器到退出后两帧，两端的写入、按钮与页面变化相同。早期静音跟踪会遗漏内联写入，改以主总线记录复核的结果见 §399。

| 之前的操作 | 断线后按保存 | 退出 | 每端检查 |
| --- | --- | --- | ---: |
| 没有保存过，目标为 0 | 第 13 帧开始，第 14 帧加图一次并保存、恢复按钮 | 第 16 帧 | 19 帧 |
| 曾从 83873 导出，追加 41 帧，目标留在 83913 | 第 55 帧开始，第 56、57 帧各加图一次，均未保存 | 第 58 帧再加图一次，退出并解除静音，没有保存调用 | 61 帧 |

〔观测〕两组各留下一个非空 MP4。第二组文件来自此前已完成的操作。〔未知〕未等待任意长时间，未验证其他平台、选定区间外的录制行为或编码内容等价。攻略见[回放攻略的断线处理](guide/08-回放格式.md#43-断线后保存片段一直没有结束怎么办)。

沿用 §287 的变量，先用 `./build.sh --build-only` 在 `.gw2-build/client/` 完成玩家资源准备与导入。场景脚本要求独立回环网及空的临时内存盘，命令结束时释放该挂载内的文件。

```bash
"$P" -B re/tools/replay_clip_disconnect.py --check --player "$L" --video "$V"
cp -a .gw2-build/client "$D/client"
cp "$V" "$D/client/libgw2_rebuild.so"
unshare --user --map-root-user --mount --net --fork bash -ec '
  mount --make-rprivate /
  mount -t tmpfs -o size=768m,mode=700,nosuid,nodev tmpfs /tmp
  export GW2_CLIP_TMPDIR=/tmp GW2_BROKER_ADDR=off GODOT_SILENCE_ROOT_WARNING=1
  ip link set lo up
  exec timeout -k 3s 152s .reference/venv/bin/python -B re/tools/replay_clip_exit_scene.py --check --client "$1"
' check "$D/client"
```

## 290. 两次本地房间顺序差异

〔观测〕[开局与回合的差异记录](../fixtures/room_order_cases.json)分别摘录原版取号与命令摘要。以下比较沿用原有严格夹具。合成变换只用于解释差异，不参与通过判定。

**连接。** 〔观测〕C-28 又出现一次原版与 `bot_opening_truth.jsonl` 不同。第 1 例两次接入取号为 228、446，下一房首名士兵仍为 451。四组同场通知和两个退出时点的比较均通过。原版第 1 行首差在偏移 832，落在取号摘要内。没有当时的完整取号轨迹，不能假设未打印的后缀相等。

〔逐位〕[取号对照](../tools/room_order_cases.py)用独立的 `g4c_seedB_1shot_bot3` 原版台账取得非订阅事件及其编号。按连续块放入订阅，先复现夹具内 460 次取号的摘要 `e80aeb01…`。每个房间仅移动一次服务端接入，保持主线程最后 19 次订阅的相对顺序。20×20 种组合中只有第二次接入从 449 提前到 446、第一次仍为 228，复现 `ede83f28…` 和报错窗口。〔未知〕这个范围不穷尽所有交错，也没有识别那三条订阅的具体内容。最初未记录首差的失败仍无法归因。

**第一房也会提前接入。** 〔观测〕§310 同批的玩家版场景又出现一次 C-28，原版第一房在 224 接入，第二房仍是 449。双方四组通知和退出检查相同，原版对历史夹具的首差仍落在第 1 行的取号摘要，偏移 831。单独复跑原命令通过。〔逐位〕同样 400 种组合中只有把第一房接入提前四个位置才能得到该次原版摘要 `11d278d3…`。输出只保留每行前 219 个字符，包含完整取号摘要和首差偏移，后面的退出记录没有据此补写。两种交错均不加入 `bot_opening_truth.jsonl` 的允许值。

**下一回合。** 〔观测〕`paired_turn_scene.py` 的第 2 例另有一次第一房两个摘要不同，复原端与历史夹具相同。取号、士兵、发射者、机器人表达式、爆炸、下一回合间隔及通知数均相同。第二房整条记录也相同。两次进程间的调度并未锁定。

〔逐位〕对严格复跑通过的原始顺序只移动下列两项，分别重现失败时原版的完整命令摘要 `016afbd8…` 与通知摘要 `6cbdbd3e…`。下标从零开始，通知相对激活刻换算，命令仅取函数相关请求。

| 项目 | 移动的记录 | 移过的记录 | 下标 |
| --- | --- | --- | --- |
| 11 条命令 | 玩家 229 的空文本更新 | 玩家 232 的 `sin(abs(x))` 更新和发射请求 | 8 → 10 |
| 170 条通知 | 士兵 230 的空文本 | 士兵 234 的文本和开火 | 167 → 169 |

〔推断〕上述两个移动符合真人清空输入与机器人提交的先后互换。〔未知〕失败时缺少逐条发送、接收与线程记录。新诊断在同场差异时比较驱动参数、指定随机输入、事件重数和每个玩家自己的命令顺序，显示首处不同及相关收发时点。诊断之后仍以完整顺序核对。

在只有回环接口的网络命名空间运行最后两条。`DBG` 和 `PLY` 分别指已导入开发库与无视频玩家库的客户端项目目录。两种构建各跑两例四房、每侧 674 条规范化通知。

```bash
P="$PWD/.reference/venv/bin/python"
"$P" -B re/tools/test_paired_trace.py
"$P" -B re/tools/room_order_cases.py --check
"$P" -B re/tools/paired_turn_scene.py --check --explain-order --client "$DBG"
"$P" -B re/tools/paired_turn_scene.py --check --explain-order --client "$PLY" --wire-only
```

## 291. 新连接的六条同步消息

〔观测〕[握手探针](../tools/connection_sync_order.py)使用两个独立的 Linux 来宾，各自创建服务端。第 1 刻接入空房，第 2 刻送入版本 2.0、次版本 60 的握手。在 44 种事件的 88 个订阅中，原版 `0x3d3730` 所在的派发路径依表序调用 15 个新连接回调。探针从表内取得对象与方法地址，核对每次调用和回调栈内的入队位置。以下编号只对该初始取号条件有效。

| 订阅 | 原版回调 | 调用入队后的返回点 | 事件 |
| ---: | --- | --- | --- |
| 52 | `0x477b80` | `0x47729a / 0x4772e7` | 30 状态、29 房名 |
| 66 | `0x463750` | `0x463070` | 47 回合模式 |
| 69 | `0x5186a0` | `0x5185eb / 0x518617 / 0x518642` | 45 坐标轴、46 函数、48 计时 |

〔逐位〕同一组输入在两端的外表与子表键、掩码、容量余量、有效控制字节、迭代序列及 323 字节的七帧有序串分别相同。首帧都是 `NewConnection(89)`。外表首字固定为 77 时，单换第二字就有 10 张子表的迭代顺序改变，订阅成员未变。

| 外表两个散列字 | 事件 5 子表两个散列字 | 六条同步通知的事件号 |
| --- | --- | --- |
| 77，78901 | 88，78901 | 30、29、47、45、46、48 |
| 77，45678 | 88，45678 | 47、45、46、48、30、29 |
| 4，78901 | 15，78901 | 47、30、29、45、46、48 |
| 4，45678 | 15，45678 | 30、29、47、45、46、48 |

〔观测〕先前分开的两套离线驱动使用了表中第一行与第二行的不同输入，足以造成初始同步顺序不同。回合模式可与另三个模式分开到达。〔未知〕未穷尽散列输入、已有玩家、加入时已有其他事件等待处理的情形。不能将这三种顺序写成协议限制。

```bash
"$P" -B re/tools/connection_sync_order.py --check --player "$L"
```

## 292. 上行派发与校时的临时句柄

〔观测〕[服务端](../tools/remote_server_lifetime.py)比较 20 模块房间中除调用方连接处理器之外的 19 个管理器、队列与容器。跟踪模块计数和借用字的变化，忽略同值回写。[客户端](../tools/remote_client_lifetime.py)使用各自实际装配的 22 个模块。两侧均以受控时钟和内存流运行上游读帧、解码、分派与事件泵。此处区分共享所有权的强句柄与短暂的读写借用。

- 〔观测〕同一轮发两次 `TickRequest`。原版 `0x3dee8e` 读取当前刻，`0x3deea7 → 0x3d89e0` 写回复，清理后于 `0x3deeca` 释放时钟句柄。对应时钟强计数在写回时为 3，旧库为 2。时钟和模块表的借用均已还。〔逐位〕两条回复共 68 字节。
- 〔观测〕反向收到 `TickReply` 时，原版 `0x3e28c9` 读状态，`0x3e28e3` 写时钟后于 `0x3e28e7` 释放状态句柄，最后释放时钟。写入时状态强计数为 2，旧库为 1。8 种状态中只有 `SynchronizingResults` 与 `ExecutingResults` 跳过校时。〔逐位〕12 轮 24 条下行帧的结束刻、状态字节、出站帧和出队事件编码均相同。
- 〔观测〕7 种请求校验所属连接。归还玩家表写借用之后，原版继续保留该强句柄至目标管理器释放之后。例：皮肤请求先修改玩家 90，再依次改士兵 92、91。`0x3e061d / 0x3e0632 / 0x3e01a8` 依次释放士兵、外观与玩家句柄。错误归属分支进入输出时强计数仍为 2，旧库为 1。未知玩家没有走该输出。

| 请求号 | 归还玩家借用 | 释放玩家句柄，所属连接匹配 |
| --- | --- | --- |
| 32、34 | `0x3e090e / 0x3e0988` | `0x3e0243 / 0x3e026f` |
| 50、52、54 | `0x3e04cb / 0x3e0786 / 0x3e0a09` | `0x3e01a8 / 0x3e0219 / 0x3e029c` |
| 59、66 | `0x3e0653 / 0x3e070c` | `0x3e06e8 / 0x3e01ec` |

〔逐位〕连续请求、单人、双人分别有 5、23、28 次分派，回包 28、53、220 帧。固定散列输入后核对完整有序字节。〔观测〕三组旧玩家库的释放顺序分别相差 2、8、9 次，修后均相符。旧库为 `50b5cc82` 的无视频玩家库，SHA-256 前缀 `e482f900`。可用 `--previous` 另测负对照。沿用 §287 的两种库。

```bash
for lib in "$L" "$V"
do
  "$P" -B re/tools/remote_server_lifetime.py --check --player "$lib" --trace
  "$P" -B re/tools/remote_client_lifetime.py --check --player "$lib" --trace
done
```

移除玩家还涉及相邻两次只读借用。不同编译结果的实测与复跑参数见[§300](#300-移除玩家时的两次查询)。

### 292.1. 收到函数点列时的队伍句柄

〔观测〕同一轮投递 210 的队伍、表达式 `x` 与修正文 `0`、起点 `(-1,0)` 和终点横坐标 1，无需士兵归属就能进入采样。原版 `0x3e2c83` 归还队伍借用。`0x3e2d35` 经槽 `0x9bac98` 调用 `0x3c2530`。`0x3e44d4 → 0x456810` 写入点列并发布，直到 `0x3e4507` 才释放队伍句柄。采样期间队伍强计数为 2、借用为 0。旧库强计数已回到 1。

〔逐位〕19 轮 54 帧对照中的点列、原文和修正文、激活时刻、历史记录、出队事件编码和出站帧相同。〔观测〕9 轮有临时句柄差异，修后消失。文本历史另有 15 次回调、11 次追加，归属依据处理事件时的士兵表。〔未知〕这些计数变化未显示玩家可见差异，没有验证异常展开或其他平台。

## 293. 重新开局与等待执行的死亡

〔观测〕[重开探针](../tools/life_restart_order.py)在同一 22 模块客户端中启用状态管理器的服务端路径，固定散列输入和时钟，连续两次调用开局。原版 `0x470b70` 的复活会清理每个实体已记录的死亡时刻，保留未处理的死亡桶。先归还士兵表借用再查靶表，士兵强句柄仍保留到最后一个靶子的生命事件入队。

〔观测〕把同一玩家的士兵数从 3 改为 1。原版 `0x476320 → 0x476830` 两次入队的移除事件都指向 71。若先处理两条移除，`0x454420` 删除桶内两份 71。若第 9 刻先到，`0x454020` 先取出整桶，`0x4540aa → 0x454b40` 按原顺序发布，包含两次 71。重复处理同一刻不会重发该桶。

| 人工安排的顺序 | 第 9 刻发布的死亡 ID | 步骤 | 出队事件 |
| --- | --- | ---: | ---: |
| 移除后重新开局，再到第 9 刻 | 70、73、74 | 24 | 195 |
| 先到第 9 刻，再处理移除 | 71、70、71、73、74 | 25 | 198 |
| 移除后到第 9 刻，再重新开局 | 70、73、74 | 25 | 196 |

〔逐位〕两侧 589 条出队事件的序列化字节一致。〔观测〕同步核对 13 个模块的句柄与借用、存活、死亡和待执行表，以及直接写入和临时连接重发时的锁。〔未知〕未证明真实房间会在仍有待执行死亡时重开，或玩家能触发这些人工交错。

```bash
"$P" -B re/tools/life_restart_order.py --check --player "$L"
```

## 294. 四种节点查询与玩家页缺失分支

〔观测〕[查询位置](../tools/node_query_sites.py)与[配对执行](../tools/node_query_pair.py)沿[§135](#135-从指定节点查找后代)的四个类型检查调用关系。Linux 2.0.60 共有 31 个调用者、15 种名字。按调用者与请求类型核过 Android 和 Mac 双架构各 51 条静态边。这只覆盖这四个泛型入口。

| 查询的类型 | Linux 入口 | 递归查找 | 调用处 |
|---|---|---|---:|
| `GraphwarRootNode` | `0x3ab590` | `0x3ae650` | 24 |
| `GraphwarSetupControl` | `0x3ab0a0` | `0x3ad220` | 3 |
| `Control` | `0x3ab190` | `0x3acb00` | 17 |
| `VBoxContainer` | `0x3aafa0` | `0x3ab990` | 7 |

〔观测〕本轮优化玩家库有 36 处调用、3 处尾跳。沿可见的辅助方法向上展开，按调用者、类型与名字复算，56 条路径有 51 条匹配。其余来自玩家页构造时查两块遮罩、函数框 `set_fx_button_icon_mode` 查根和两个相册桥。〔未知〕仅凭这些静态差异无法断言执行频次不同。相册两处的接收者差异后来已复现，见[§367](#367-相册节点的查找范围)。

〔逐位〕从最内层调用指令开始，用分叉树安排首个、深层、兄弟、末尾命中，同名错型、错名、缺窗口和缺树八种情况。按指令和名字去重，原版 51 个样本对应玩家库 39 个，另跑玩家库 4 个额外样本。命中时核对引擎类 24 字节、项目类 32 字节，未命中只核对 8 字节标记。〔观测〕同名但错类型仍查其子树。另比遍历、转换、释放和缺树、缺窗口的失败点。外层辅助链按静态证据计。

〔观测〕[玩家页缺失探针](../tools/player_node_misses.py)把错名、错型各送一次。三个外观列表、点选时的根、两个背景和三种状态各两块遮罩都进 `Option::unwrap`，有 12 个独立的源码位置。以 `0x4f81df / 0x4f8257` 为例，原版行列分别为 `230:113 / 233:111`。旧实现附带节点名字且循环共用位置，现按原顺序逐项查询。准备页 `ChatPopUp` 在 `0x4d077f` 后把空值存入字段，仍为可选。合计 26 次返回空值。缺节点用例为人工输入。复核五个列表查询时还要跟踪内联的类型检查和共享失败入口，见[§374](#374-外观控件的类型和子节点数组)。

以下各节从仓库根复跑。`P` 是 `.reference/venv/bin/python`，`L` 是保留符号的 Linux 优化玩家动态库，`D` 和 `C` 是已导入资源的开发版、玩家版 Godot 工程。各编译配置须使用对应的库。

```bash
"$P" -B re/tools/node_query_pair.py --check --player "$L" --cross
"$P" -B re/tools/player_node_misses.py --check --player "$L"
```

## 295. 准备页行与实体标签的持有顺序

〔观测〕[房间行](../tools/setup_row_handles.py)沿[§158](#158-准备页玩家行的四条刷新路径)比较行身份、槽位转换、纹理调用、士兵列表及后端借用。原版前 60 批共 63 次行刷新，另 12 批包含同帧移除重加、缺名与空名、同时换队、无子槽和延后分队。两端分别得到相同的 11,260 和 1,738 条有序记录。这组样本在每条消息后排空本地队列，全部消息派发完只刷新一次界面。同号同队移除重加在该安排下复用旧行，缺名时不写标签。收包后统一出队的差别见[§327](#327-准备页在收包和出队之间读到什么)。旧库省略了行实参的复制、图标查询前的向上转换等步骤。复原端现保存士兵列表到循环结束，以独立句柄调用各刷新方法。

〔观测〕新建行会使房主缓存失效。下一次刷新即便房主没变，也必须取得 `PlayerListContainer`。手动移除它后，Linux `0x4d4534 / 0x4d453d` 转到 `0x4d673b`，在 `298:149` 退出正常流程。旧库继续刷新模式。另在行尾更新期间重入四个按钮，各自遇到已借用的后端，原版行号为 263、270、277、284。正常场景保留该容器。

〔观测〕[标签探针](../tools/entity_label_lifetime.py)在同一实体上依次触发首次显示、死亡、迟到的名字、移动、回退和复活。四次替换均先在表项仍可见时调用 `queue_free`（原版返回 `0x4ba5ac`），再删除表项、填充新标签并插入。旧库在请求释放前就已删去表项。名字变化本身没有让干净标签当帧重建。此处检查请求的顺序，未测 Godot 何时真正销毁旧标签。

```bash
"$P" -B re/tools/setup_row_handles.py --check --player "$L"
"$P" -B re/tools/setup_pair.py --check --player "$L"
"$P" -B re/tools/entity_label_lifetime.py --check --player "$L"
for test in setup_binding_scene setup_entry_scene play_mount_scene; do
    "$P" -B "re/tools/$test.py" --check --client "$D"
    "$P" -B "re/tools/$test.py" --check --client "$C" --ui-only
done
for test in entity_process_scene entity_ring_scene; do
    "$P" -B "re/tools/$test.py" --check --client "$D"
done
```

## 296. 特效的节点句柄和分帧

〔观测〕[特效回调](../tools/effect_base.py)各测有客户端和无客户端两种返回，另测缺根和后端已被独占。两端 6 条正常、6 条失败路径逐项一致。旧库 `239e0606…` 的 12 条轨迹都能被区分。失败停在 panic 入口。初版未验证回调借用时写入哪一份句柄，补证和修正见 §389。

- `ready` 从 `0x4e25b0` 进入。取得后端独占借用后，若有客户端，依次刷新障碍和时钟。两个回调各自在注册前取得抽屉句柄，注册调用在 `0x4e281b / 0x4e28ac`。
- `process` 在 `0x4e3015` 取得基类可变借用，查根成功于 `0x4e30b4` 结束借用，之后绑定根。缺根分支到 `0x4e378e` 时仍有借用。请求重画时后端仍有读借用。
- `draw` 在 `0x4e153c..0x4e1587` 的基类借用中复制第一个画布句柄。查根在其后。客户端存在时另取画布供尺寸和变换共用，原版 `0x4e16fe / 0x4e17c0` 收到同一地址。绘制粒子用第一个画布。

〔观测〕[实播分帧](../tools/effect_process_scene.py)复用[§271](#271-特效首次处理的时刻与随机输入)的四种构造记录。比较 Linux 发行版和开发版，按主线程的回放与时钟读数推进。每帧保留步进时刻及次数，同一 tick 内忽略哈希桶遍历顺序。暂停计 16 帧，总计 89 帧。四次首次补步的 `(当前, 起始)` 依次为 `(124,123) (128,127) (132,131) (136,135)`。构造时取得线程随机源的次数分别是 160、192、384、192。

| 自播放第 65 帧起的时钟改变量 | 末 tick | 按起始时刻排列的步数 | 合计 |
|---|---:|---|---:|
| −1 tick | 172 | 24、44、40、36 | 144 |
| 0 | 173 | 24、45、41、37 | 147 |
| +1 tick | 174 | 24、46、42、38 | 150 |

〔观测〕三组逐帧配对通过。自然计时保留首处差异作为诊断，分开运行时同为 89 帧也曾有 144 和 146 步。〔未知〕只有总次数时，无法判断具体在哪帧产生差异。这组探针也没有对齐粒子随机值。

```bash
"$P" -B re/tools/effect_base.py --check --player "$L"
"$P" -B re/tools/effect_scene.py --check --client "$D"
"$P" -B re/tools/effect_process_scene.py --check --client "$D"
for shift in -1 0 1 wall; do
    "$P" -B re/tools/effect_process_scene.py --check --client "$D" --clock "$shift"
done
```

## 297. 棋盘绘制与障碍纹理回读

〔观测〕[棋盘句柄](../tools/plane_stack.py)在两份 Linux 库各跑三次绘制、三次含两个矩形的刷新和一次空队列。绘制时，尺寸和变换使用 `0x4b5f3e..0x4b608d` 内取得的画布。边框另借基类。绘制弹头前在 `0x4b6b68..0x4b6bc5` 复制句柄，调用 `0x4b6bd8` 前归还借用。旧实现整帧共用一次向上转换。

〔观测〕[更新队列](../tools/obstacle_queue_oracle.py)核对两种朝向下的七个矩形。刷新时先复制一次父节点句柄，再于 `0x4b8626` 为每个矩形各复制一次。冷启动挂接精灵在 `0x3ee5ea` 再取一次。旧库把父节点按引用传入，省略逐矩形的复制。两版在此前的七组像素、矩形位置及锁顺序检查中都能通过。

〔逐位〕[失败与重试](../tools/obstacle_texture_retry.py)在同一个实例上连续调用四次。两次冷启动各 512 字节 LA8 相同，热更新写入下标 5、7、9 的值为 253、252、251。〔观测〕强制首次建纹理失败时保留新图像，重试成功才添加精灵。两端在前三次调用各请求释放一份旧图像。强制在查询障碍时清除纹理后，原版 `0x3ee318` 与复原端都归还借用并跳过锁、像素处理和上传。〔未知〕实际引擎是否会在这里丢失纹理。该实验控制了 Godot 调用返回值。

〔逐位〕[双端引擎回读](../tools/plane_upload_scene.py)另在独立 Xvfb 中让原版分别与玩家版、开发版回放同一份合成事件。初始化、打开、添加、挖洞、缩放、镜像、恢复、清空、重填、退出和重进共 11 个时点，每端逐次比较 `1000 × 600 × 2` 字节，共 13,200,000 字节。均为 LA8，完整缓冲和变换字节相同。〔观测〕另核对每次八个采样位置的透明度、精灵和纹理身份是否保持。渲染环境为 Linux X11、OpenGL Compatibility、Mesa llvmpipe。〔未知〕硬件显存传输量、其他渲染器和任意游戏帧的结果。

```bash
"$P" -B re/tools/plane_stack.py --check --player "$L"
"$P" -B re/tools/obstacle_queue_oracle.py --check --player "$L"
"$P" -B re/tools/obstacle_texture_retry.py --check --player "$L"
"$P" -B re/tools/plane_upload_scene.py --check --client "$C"
"$P" -B re/tools/plane_upload_scene.py --check --client "$D"
"$P" -B -m unittest discover -s re/tools -p test_plane_upload_scene.py
```

## 298. 录制器的状态和保存顺序

〔观测〕[保存探针](../tools/replay_storage_pair.py)执行 Linux 原版与复原端发布构建的录制器。原版构造入口为 `0x3d5260`，在登记回调前截停，后续从 `0x3d4fa0` 输入事件。时钟查询固定到可计数的句柄，文件系统、Godot 数组底层操作与时间由探针提供。两端各自执行事件克隆、序列化、压缩和释放。§30 另查真实订阅链。

- 〔观测〕九种初值（含尚未收到状态）分别接八种状态，共 72 组。先在刻 `u32::MAX` 插入名字，再在刻 0 插入状态。第一次进入 `EndingGame` 才自动保存，存储时已是状态 6。从 6 转入 `Setup` 时先追加本条，`0x3d5114` 清零长度，`0x3d5133` 析构时仍读到 6，`0x3d5141` 才写 1。另一次连续 20 步覆盖重复结束、同秒手动保存、空向量、打开失败和存储返回假。固定秒数能验证目标路径相同，未模拟宿主文件覆盖策略。
- 〔观测〕`0x3d5740` 先建目录、取秒数、打开文件。非空成功路径在 `0x3d5d53 → 0x506280` 把压缩向量移进数组转换，`0x50650d` 已释放压缩缓冲。之后依次为 `0x3d5d7b` 存储、`0x3d5d89` 释放数组、`0x3d5daa` 关闭、`0x3d5dd6` 释放文本、`0x3d5e04` 解除文件引用、`0x3d5e3a` 清空事件。打开失败仍清空。两端送到存储接口的 20 份 gzip 均〔逐位〕相同，含存储返回假的尝试。
- 〔观测〕分别在 `write_all`（`0x508910`）和结束压缩（`0x50b380`）注入一次错误，`0x3d5c6b / 0x3d5d17` 跳过存储并进入 `0x3d5d8f` 的关闭路径。前者先关闭再释放编码器缓冲，后者相反。给 `0x3d59c4` 注入序列化失败标志，`0x3d5f13` 进入 `Result::unwrap` 的默认报错。探针停在 panic 入口。遇到内联写入时，沿编码器直接调用或经 `write_with_status` 找到压缩入口。在首次压缩结果检查处注入，若有重试还要验证两处分支使用同一错误出口。〔未知〕这些内存写入异常在实际游戏中的可达性，未测试栈展开。
- 〔观测〕以 `8e1955f9` 玩家库作负对照，20 次存储的资源顺序、两次清空时的状态和三处错误处理均与原版不同。修订后在含和不含视频的两个玩家构建都通过。离线测试用的 `compress_replay` 已移到验证层，两端实际保存都走各自的 `save_game`。

### 298.1 初始空值的表示

〔观测〕原版 `0x3d52d4` 把录制器 `+48` 初始化为 8，本机 rustc 1.99.1 构建写 255。[编译对照](../tools/option_layouts.py)用工程的枚举定义，在 Linux x86-64 上检查向 `MaybeUninit` 写 `None` 的 LLVM IR，只比较实际写入的字段。

| 类型 | 偏移与位宽 | rustc 1.96.0 | 1.99.1 和 1.101.0 |
| --- | --- | --- | --- |
| `Option<GraphwarGameState>` | +0，8 | 8 | 255 |
| `Option<Instant>` | +8，32 | 1,000,000,000 | `0xffffffff` |
| `Option<String>` | +0，64 | `0x8000000000000000` | `0xffffffffffffffff` |

〔推断〕工具链变化能解释初值差异。保留 `Option<GraphwarGameState>`，分别核对初值和后续状态，不把空值编码写成线协议常量。原始字段声明仍未知。

### 298.2 两端读取后交回各自录制器

〔逐位〕[读写探针](../tools/replay_corpus_pair.py)在原版 `0x3d7950` 和复原端 `load_game` 分别读入同一份数据，把各自的 80 B 事件向量移交本端录制器。逐文件检查解析行、事件标签与 tick 顺序、返回容量、保存后的析构顺序、JSONL 和 gzip。冻结输入先核 SHA-256，全程只读。

| 输入 | 事件 | 结果 |
| --- | ---: | --- |
| §30 的 17 组内存样本 | 92 | 16 次取缓冲、11 次进入分行、111 次尝试解析，两端重写的 gzip 共 2,138 字节 |
| 401 份冻结回放 | 103,183 | 32 类事件，重写后明文 10,608,222 字节、gzip 1,025,938 字节，两端逐份相同 |

〔逐位〕输入压缩包合计 1,025,984 字节。321 份重写结果等于输入，其余 80 份共 101 行差异，逐行限定在 `FunctionPoints.end_x`。这里比较的是读入类型再重写，直接压回原始明文见 §30.2。

〔观测，历史构建〕17 例中 11 例的临时分配尺寸序列不同。交接次序修订及工具链复测见 §410、§411。16 次打开成功时，原版在 `0x3d8342` 调用 `unreference` 后才于 `0x3d837e / 0x3d838a` 写返回槽，本机玩家库调用时已写。文件、输入副本、解码文本与两块解码器缓冲的释放顺序相符。探针的 `unreference` 返回假，没覆盖最后一个引用的引擎析构。

〔观测〕另用 Godot 4.7.2 调试构建和临时用户目录实跑。首次扫描缺失目录时只接受 §217 所见的那一条 `get_files_at` 错误。第 7 关结束自动保存，第 0 关中途退出保存，播放后仍只有这两份录像。扫描冻结语料得到 390 行。录制事件数量和文件长度随实机时序变化。

复跑时用 `P` 指向装有 Unicorn 和 Capstone 的 Python，`L` 指向带符号的 Linux 玩家库，`D` 指向已导入调试库的 Godot 工程，`R96` 和 `TC` 指向相应 Linux 工具链根目录。

```bash
"$P" -B re/tools/replay_storage_pair.py --check --player "$L"
# --previous 只验当时的提前交接。复核现版用 §411
"$P" -B re/tools/replay_corpus_pair.py --check --player "$L" --all --previous
"$P" -B re/tools/option_layouts.py --check --reference "$R96/bin/rustc" --player "$TC/bin/rustc"
GW2_ORACLE_PYTHON="$P" cargo test --release --offline --test game_recorder_truth --test replay_reader_truth
GW2_BROKER_ADDR=off "$P" -B re/tools/live_replay_check.py --client "$D"
```

## 299. 状态管理器的事件发布位置

〔观测〕[队列借用位置](../tools/state_emit_locations.py)以 Linux 2.0.60 的 `0x9bac80 → 0x3d3530` 和 `0x9ba6d0 → 0x9252f0` 为锚，核对每次添加事件前的载荷写入、借用检查和对应的失败位置。范围包括内联到其他函数的调用和通过寄存器的调用（如 `0x470f51 / 0x470f8a`）。只看状态管理器的这 12 种事件。以下位置均在原版 `src/graphwar_game_state_manager.rs`。

| 路径 | 行号 | 事件编号，按列出顺序 |
| --- | --- | --- |
| 回合上限、计数、房名、状态 | 182、191、203、256 | 57、58、29、30 |
| 封禁请求、锁房 | 340、454 | 72、69 |
| 移除玩家、移除士兵 | 554、559 | 14、14 |
| 开局同步连接的建立和移除 | 572、573 | 5、6 |
| 请求开火、上报、批量开火 | 660、677、684 | 33、33、33 |
| 锁房拒绝、非准备状态拒绝 | 1040、1044 | 6、6 |
| 清空封禁请求、函数计算完成 | 1111、1129 | 73、38 |

〔观测〕原版 65 处静态入队调用对应 17 组行列位置。`8e1955f9` 的 41 处调用只落到两组，通用 `emit` 合并了其中 16 组的借用。修订后的含视频和无视频构建各为 47 处、17 组。这些数字随内联改变。独立的 660 行含 `retain`，使用 `0x475514 → 0x3caa20` 核对。

- `0x477169 / 0x477170` 先查状态。非 `Setup` 在 `0x4771bc` 拒绝，`Setup` 下才由 `0x477172 / 0x477179` 测房锁。两者都发送 `ConnectionRemoved`，原版借用位置分别为 1044:42、1040:46。满员判断在 `0x477253`，不走这两处拒绝。
- `GameNameInfo` 在成功借用队列之后才克隆房名（如 `0x47804f → 0x478061 → 0x478093`）。原版的 26 处与本机两构建各 7 处都是这个顺序。旧库三处都先克隆。判据是调用和借用检查的先后，未发现普通房名内容不同。
- 〔推断〕同一行列位置和同一事件构造支持将房名、状态、玩家移除分别合并到 `send_game_name_info`、`send_game_state_info`、`remove_player`。名称与原始源码的提取方式未知。保留 `Option<String>` 表示移除原因，空值内存差异见 §298.1。

## 300. 移除玩家时的两次查询

〔观测〕[五份原版的控制流](../tools/remove_player_sites.py)中，玩家所有者和最小连接号从同一个玩家表读取。设原借用计数为 `b`。空表直接恢复。非空表即使未命中目标也继续查询最小连接号。Windows 使用首选加载地址，其他平台按各自映像地址。

| 2.0.60 | 首次写 `b+1` | 空表恢复 `b` | 非空重写 `b+1` | 非空恢复 `b` |
| --- | --- | --- | --- | --- |
| Linux | `0x4755e8` | `0x47569e` | `0x4756ad` | `0x47575a` |
| Android | `0x4ab80c` | `0x4ab8bc` | `0x4ab8cc` | `0x4ab978` |
| Windows | `0x18005a7aa` | `0x18005a865` | `0x18005a870` | `0x18005a91d` |
| Mac Intel | `0x185eaa` | `0x185f65` | `0x185f74` | `0x18602e` |
| Mac ARM | `0x8c4fc` | `0x8c5b0` | `0x8c5bc` | `0x8c664` |

〔观测〕五份样本的模块解包、共享借用、封禁与移除的队列借用分别指回 334:117、335:59、340:42、554:26。[直接调用](../tools/player_removal_scope.py)以双人表、`b = 7` 核对房主、非房主、未命中三例，另在空表下以 `b = 0` 核对一次。非空时计算散列期间计数为 8。只有非房主触发先发 72，四例都发 14。入队时已恢复 `b`，玩家管理器强引用仍为 2，返回后为 1。

〔观测〕本次 Linux rustc 1.99.1 无视频库（SHA-256 前缀 `adf8e38d`）逐次写入吻合。含视频库（`cb839e9d`）在两次查询之间先还后借，两者的业务源码相同。§292 的单人序列第 23 步出现这一处差异，78 条事件、53 帧共 2,656 字节及等待名单仍一致。`50884ecf` 两种构建也曾出现分开读。〔推断〕保留对同一 `RefCell` 的两次只读查询。仅凭优化后的同值写回不能唯一还原源代码中的守卫数。

[上行探针](../tools/remote_server_lifetime.py)默认仍要求借用变化一致。`--expect-split-remove` 单独要求上述差异恰好发生一次，保留原始读写记录和 `equal=false`，检查前后所有操作、查询间指令与发包。其他路径不放宽。[负对照](../tools/remove_player_controls.py)拒绝五份映像各十个改错样本，另拒绝借用重叠、中间插入队列操作、提前释放、前置权限顺序变化和额外写入。

复跑 §299–300 用 `P` 指向安装了 Capstone 与 Unicorn 的 Python。`L` 和 `S` 根据上表实测分别选择保留同值写入的 Linux 玩家库与分开借用的库。更换编译器或改动其他模块后应重新观察。

```bash
"$P" -B re/tools/state_emit_locations.py --check --player "$L"
"$P" -B re/tools/remove_player_sites.py --check
"$P" -B re/tools/player_removal_scope.py --check --player "$L" --split "$S" --trace
"$P" -B re/tools/remote_server_lifetime.py --check --player "$L" --trace
"$P" -B re/tools/remote_server_lifetime.py --check --player "$S" --trace --expect-split-remove
"$P" -B re/tools/remove_player_controls.py --split "$S"
```

## 301. 分队、配色与位置的发布次序

〔观测〕实际事件泵之前执行的改表和借用，即使最终发包相同也可能不同。以下对照固定散列输入，按实际表遍历顺序核对。人工冲突都停在 panic 入口，未执行栈展开。

- [队伍](../tools/team_queue_pair.py)。Linux `0x3c1c1c / 0x3c1c1f` 做有符号比较。仅当 Team1 的条目数严格较大才选 Team2。新增、同队覆盖、切队都发 24，删除命中才发 25。写入表后仍持锁入队。重发持锁遍历，每项先借队列，再在 `0x3c1ddd / 0x3c1de0` 读键和队伍，加入事件后归还队列。新增、重发、删除的借用失败调用分别为 `0x3c190f / 0x3c1e65 / 0x3c1ae1`，对应 91:26、129:30、98:30。先前把两种 24 共用一处入队，重发还会提前读键值。
- [颜色和位置](../tools/color_position_scope.py)。颜色分配（含用尽时的随机分支）、远端赋色、整表重发三组检查分别在 `0x464f61 / 0x3e3c71 / 0x4654ca`，对应 92:26、114:26、124:30。重发在 `0x4654e0` 取得队列写借用后才于 `0x4654e9` 起读桶。赋色入队后再写表，与队伍相反。旧库把三处都收进一个通用方法。
- 位置写入在 `0x3c64d6 / 0x3c64de` 首次读齐 24 字节，`0x3c64f7` 加锁，`0x3c6536` 插表，`0x3c655f` 解锁，`0x3c656f` 检查队列。插入仍可能重读入参。重发先快照编号，再逐个查位置，解锁后才借队列。发布时的两个位置为 112:26、133:34。写入、单查、快照、移除的四个锁失败位置为 111:26、116:26、120:26、142:34。

〔逐位〕队伍探针覆盖 36 个实体和 279 步，比较表项、迭代顺序、查询返回低字节与 310 条通知的有效字段，含重发 228 条。另有 13 组边界。颜色与位置探针只检查选定分支和访问顺序，未穷举所有颜色与坐标。

## 302. 重发期间的队列与移除订阅

〔逐位〕[姓名与排名](../tools/name_rank_pair.py)比较名单、通知字段、桶序、姓名 UTF-8 和容量。两端姓名 175 步、232 条事件，排名 179 步、236 条事件，分别包含 15 步已有夹具。〔观测〕另测姓名 8 组、排名 10 组借用冲突。设置时先改表，再在队列冲突时到达 `0x519404 / 0x45513f`。空表重发和移除缺项不要求借队列。弱引用失效则跳过。

〔观测〕[事件泵](../tools/event_pump_pair.py)运行实际订阅和 `0x3d3630`，在容量 8、头下标 5 的满队列中，分别在移除一人前后重发姓名。第一次重发引起扩容，仍先投递原有八条，再投递重发的五条和四条。队列在回调前已归还，`0x518f10` 逐名借用，在持有期间克隆和入队。观察回调拿到同一个栈上事件，回调全部返回后才在 `0x3d3893` 析构当前事件。三种散列输入各测直接投递与暂存后冲刷，另有八组冲突。每份玩家库共 2,504 项归一化记录与原版〔逐位〕匹配。观察者由探针提供，步数只描述这些样本。

〔观测〕[士兵移除订阅](../tools/soldier_removal_entry.py)在 Linux 从回调表 `0x9569a8` 经 `0x455720 → 0x3d1ee0 → 0x4556d0` 进入 `0x444fd0` 的保留逻辑。原版和玩家库各做 11 例，包含队列、暂存、直接调用、消费回调、借用冲突、错投和过期。Android 与 Mac 双架构另各核对前五例，保留逻辑入口分别为 `0x468224 / 0x1071e0 / 0xa8f80`。没有据此认定三个平台的异常路径相同。

〔观测〕[本地玩家](../tools/local_player_variants.py)在真实事件泵只收到相应的 7、13、14。另将错误事件直接交给三个订阅闭包共 12 次，均在写表和入队前进入 `explicit panic`，原版调用点为 `0x51a5e8 / 0x51a47d / 0x51a6e0`。姓名移除入口 `0x519030 → 0x5190b7` 同样如此。复原端原有四条自定义报错已撤掉。〔未知〕实际游戏会否误投。

```bash
for t in team_queue_pair color_position_scope name_rank_pair event_pump_pair local_player_variants; do
    "$P" -B "re/tools/$t.py" --check --player "$L" || exit 1
done
"$P" -B re/tools/soldier_removal_entry.py --check --player "$L" --cross
```

## 303. 函数文本与移除编号在何时复制

〔观测〕Linux 2.0.60 的 `set_function` 在 `0x4561db` 更新表，随后依次释放旧 token、原文、修正文本和点列。在同一把锁内，先为事件复制非空修正文本（`0x4562b5 / 0x4562ce`），再独占借用队列（`0x4562ec / 0x4562fc`），最后复制原文（`0x456317 / 0x456334`）并在 `0x45638f` 发布 35。旧玩家库先借队列，先复制原文。两端出现差异的 6 组中，有 3 组能正常入队。

〔逐位〕[函数替换](../tools/function_records_pair.py)用实体 210 的旧行，更新时刻 101，激活时刻 115，另有三个点。到 210 时，10 组都已更新行并清空激活状态和点列。比较有效文本、token、常量和时刻，排除未启用字段。修订后 6 组发布的载荷、2 组队列借用冲突和 2 组受控分配失败的停止位置均与原版对应。以 `sinx` 和 `sin(x)-0.875` 为例，队列已有读者时原版已复制 12 字节修正文本，旧库未复制。失败样本在栈展开前停止，不代表常规游戏会失败。

〔观测〕[回合表移除](../tools/turn_removal_oracle.py)从客户端队列送入 5 次通知，共 8 次相关回调。原版在 `0x4635a5 / 0x4635a8` 读取并保存编号副本，`0x4635bc` 取锁后，哈希与删除共用栈上副本。旧玩家库在锁内从事件读两次。按值取出编号后，两端均先读一次再取锁。包括士兵、未持有回合的玩家以及已有回合的玩家。〔逐位〕两版所比事件序列化字节、回合顺序、游标和名单未发现内容变化。

## 304. 同一处挖两次和清图后仍在等待的洞

〔逐位〕[待执行挖洞](../tools/obstacle_pending_pair.py)以两个种子各跑 107 步，每步比较 Linux 2.0.60 与玩家库的 600,000 字节掩膜，另比较每条发布时的掩膜、队列、待办桶、借用变化和回合状态。在半径 5 的实心障碍上，同一拍排入 `A B A C B A A B C`。9 个圆依次落地，比较下表两次操作各自前后的掩膜。所有改变处在两次读取时均仍能挡住采样点。判定见[棋盘掩膜](08-plane.md) §3.1。

| 圆心与半径 | 第几次操作 | 改变字节数 | 首个变化的下标 | 原值 → 新值 |
|---|---:|---:|---:|---:|
| A (1, 1), 0.25 | 3 | 28 | 315517 | 43 → 78 |
| C (0, 0), 0.5 | 9 | 56 | 290496 | 58 → 103 |

〔观测〕远端 41 在 `0x3e2f6f / 0x3e2f7e / 0x3e2f8d` 依次比较 x、y、半径。待办表含 23 个不同 tick，最深一次检查 23 个 x。移走 10 桶后再查 20 个有限圆，只有仍在表内的圆继续抑制回显。正负零相等，任一字段偏一格或含 NaN 均未命中。NaN 只用内存事件直接构造。

〔观测〕在装齐 22 个模块的客户端内，临时将第 7 槽设为服务端角色。两次空结果经回合触发器到 `EndingGame`，303 回到准备页。清图、补墙、再开局后，501 的桶和向量还在。保持时钟为 303 并送入 `Tick(501)`，旧桶挖掉新墙。保留第 12 槽的额外强引用时，销毁客户端后最后 13 桶仍在，释放最后一个引用才一起析构。〔未知〕未测自然对局出现跨局待办的频率。

〔观测〕另比 4 个受控停止点。管理器借用冲突时未执行 tick，排队时的冲突发生在追加之后，到期时的冲突发生在移走整桶、画完首个圆并解锁之后。误把 41 送给只订阅 0 的回调时，原版 `0x3f1e08` 传 `explicit panic`（`graphwar_obstacle_manager.rs:295:18`）。旧库的附加文字已移除。两端行号有别，正常订阅没有这条误投路径。

本节与 §303 均在 Unicorn 内执行原版与保留符号的 Linux 玩家库，用受控的时钟、分配器和系统边界。在仓库根执行以下命令。可选 `--previous` 指向修订前的玩家库作负对照，函数替换探针锁定了 `9f0f970b` 开头的 SHA-256。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home" CARGO_TARGET_DIR="$PWD/.reference/cargo-home/target"
cargo build --release --offline --locked -p gw2-rebuild --no-default-features --features player-build
L="$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
P=.reference/venv/bin/python
for x in function_records_pair turn_removal_oracle obstacle_pending_pair; do
    "$P" -B "re/tools/$x.py" --check --player "$L" || exit 1
done
"$P" -B re/tools/obstacle_pending_pair.py --check --player "$L" --trace
```

## 305. 界面回调先装箱再向后端取号

〔观测〕[后端订阅探针](../tools/backend_subscription_player.py)先复查 Linux 2.0.60 的阳性调用 `0x3c30c1 → [0x9bac98] → 0x3c2530`。六个调用函数中有 19 处经 `[0x9bb030] → 0x514b40` 登记。每次先分配捕获，RCX 传数据地址，R8 传虚表。19 处尺寸均与虚表相符，对齐均为 8 字节。下面按函数列出一次登记的捕获大小。

| 调用方入口 | 模块 | 捕获字节数 |
|---|---|---|
| `0x3dc7f0` | 对局页 | 2 份各 8 |
| `0x4b4130` | 实体 | 6 份各 24 |
| `0x4b7a70` | 棋盘 | 3 份各 24 |
| `0x4bf550` | 声音 | 4 份各 8 |
| `0x4cf670` | 准备页 | 状态 24，聊天 96 |
| `0x4e25b0` | 特效 | 2 份各 24 |

〔观测〕由对局页登记函数信息和发射。在分配时读取持久表借用值和下一个号，最后核对登记键。原版两组依次为 `(0,1,1)`、`(0,2,2)`。修订前的玩家库在后端内装箱，读数为 `(−1,2,1)`、`(−1,3,2)`。改由各调用方传 `Box<dyn FnMut(&GraphwarEvent)>` 后两组相符。后端 `0x514c23` 替换同键值时，旧名字和捕获在独占借用内释放，析构入口已能看到新值。随后 `0x514c75` 归还借用，`0x514c79` 克隆表引用，再安装代理。

〔逐位〕固定散列种子，实跑回放客户端、22 个模块和队列。按 7 个状态核对所比事件标签、两层编号、投递次序、借用与引用计数。29 次代理调用中 28 次到达界面，1 次查不到键。代理捕获 16 字节。队列 `0x3d372d` 调虚表 `0x961fa8` 的 +32 槽，`0x5153f0` 查表，命中后 `0x5154c9` 调界面的 +32 槽。两次转交沿用同一事件地址。另将最后一个强引用交给代理，核对空表、命中和缺键时的消耗调用。正常队列未见调用 +24 槽。

〔观测〕在模拟器内主动回拨编号，令第二组的函数信息覆盖第一组的发射键 2。旧的事件 33 代理仍查键 2，遂调用第二组的函数信息回调。重建客户端后旧代理释放，按现表重新安装。另有 8 组受控借用冲突，覆盖登记、重订阅、两种代理调用和嵌套借用，止于错误入口。〔未知〕没有在自然对局中观察到这些人为碰撞或重入。

## 306. 订阅是否返回安装结果

〔观测〕[返回值对照](../tools/backend_subscription_returns.py)执行原版 Linux 和 Android 的登记、安装与重订阅。Linux `0x515320` 在无客户端且持久表还有其他所有者时减强引用，在 `0x5153b5` 返回。入口预置 AL 为 2 或 255 都原样保留。有客户端时尾跳队列登记。实际从对局页登记的四次 AL 均为 0，最后两次已经装好。旧实现则依次产生 0、0、1、1。

〔观测〕空表、两项但无客户端、四项且有客户端，Linux `0x514d80` 在三种情况下退出时 RAX 均为表指针。Android `0x407114` 的 X0 依次是后端指针、表指针和 0。旧库依次返回计数 0、0、4。两份原版都先借表，即使没有客户端也逐项移交强引用。空表已有写者的场景仍在读借用处停止。Linux 的回放、本地和远端三个调用点 `0x51503c / 0x5156eb / 0x515aa5` 均不读计数。

〔推断〕这三处后端方法按返回 `()` 实现。指令和调用者未支持原先额外提供的安装标志与计数，寄存器残值不必跨平台相等。测试直接核对表与投递效果。〔未知〕原作者的类型别名和签名原文。

本节和 §305 用 Unicorn，时钟、分配器、散列种子、Godot 句柄和运行时服务受控。沿用 §304 的 `L` 与 `P`，另以 `--features player-build,video-codecs` 编译后重复。两个脚本各有独立负对照。前者使用改动前的玩家库会在装箱顺序上失败，后者可用 `--previous` 传入仅保留旧返回值的中间库。

```bash
"$P" -B re/tools/backend_subscription_player.py --check --player "$L" --require-boxed --list
"$P" -B re/tools/backend_subscription_returns.py --check --player "$L"
"$P" -B re/tools/setup_pair.py --check --player "$L"
"$P" -B re/tools/setup_row_handles.py --check --player "$L"
"$P" -B re/tools/effect_base.py --check --player "$L"
```

## 307. 客户端一帧的调用者读取了什么

〔观测〕下列 2.0.60 客户端都从第一个参数直接取模块容器，循环退出时减少时钟的强引用。表内为十六进制调用点和入口，Linux、Android 用 ELF VA，Mac 用各切片 VA，Windows 用 RVA。Linux 用 §274 的时钟条件，§306 的后端订阅不参与是否到期的判定。

| 平台 | 根节点调用后端 | 后端调用客户端 | 等待玩家调用客户端 | 客户端入口及容器读取 |
|---|---|---|---|---|
| Linux x64 | 3a6a4e | 515df8 | 517189 | 518400、51840b [rdi+40] |
| Android ARM64 | 39d850 | 407f38 | 40966c | 40ac00、40ac14 [x0+40] |
| macOS Intel | 12e981 | 3197e | 90999 | 91a20、91a2f [rdi+40] |
| macOS ARM64 | 16fb2c | 149d04 | b95c0 | ba96c、ba980 [x0+40] |
| Windows x64 | 1c6f30 | 13003b | 131c29 | 133390、13339c [rcx+40] |

〔观测〕Linux 阳性槽 `0x9bac98 → 0x3c2530`。后端和等待路径均用 `0x9bc468 → 0x518400`。到期后 `0x518499` 先调用 tick，`0x51849f` 再泵事件。单次追赶四拍的 wait 样本退出时 RAX、RDX 为 0、8,333,330。旧玩家库 `9f0f970b…` 以 RSI 传客户端，`0x4cfc5e..0x4cfc66` 向 RDI 指定的缓冲区写回三个 u32，后端还取了中间的步数。

〔观测〕[返回值对照](../tools/client_process_returns.py)在 Linux 两个调用点返回时分别改写 RAX 和 RDX。等待玩家 5 例 140 次返回仍符合冻结记录。后端回放 5 例 38 次返回，73 处边界与对照相同。Android 还改写了客户端入口的 X8 和客户端、后端返回时的 X0/X1，六例共 27 帧结果相同。两端都只改寄存器，保持实际时钟、队列、回放状态的写入。

〔推断〕`GraphwarGameClient::process` 用 `()`，保持每次到期各调用一次 tick 和事件泵。步数等统计移到研究端。〔未知〕源程序声明能否唯一还原，编译器仍可能消去未使用的返回值。这里没有实跑 Windows 或 Mac 时钟。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/client_process_returns.py --check
"$P" -B re/tools/client_frame_clock.py --unit --check --player "$L"
```

## 308. 真实客户端和研究用会话

〔观测〕玩家执行的是 72 字节的 `GraphwarGameClient`，偏移 0、8、64 为队列、事件处理器和模块容器。保留 22 个客户端模块和原来的处理顺序。`LiveGameClient`、`FrameTicks`、离线收包统计及测试驱动集中在 [live_runtime.rs](../scaffold/live_runtime.rs)，只有测试或非玩家构建可见。六项会话测试继续覆盖本地房、重连、战役和回放，另在玩家特性下通过库内测试入口运行。`cfg(test)` 的成功不证明发布库排除了测试依赖，发布构建另查 dep-info 和实际导出。

〔观测〕内联会让同一构造调用在栈上显示为 `GraphwarGameClient::new` 或 TCP 版 `with_transport`。给 Linux 玩家库的 getrandom 返回两项 77 和 45678，读取处理器、模块容器的散列器得到 (77, 45678) 和 (78, 45678)。对照旧库 `e4c9135a…` 与本轮无视频 `f3ff36d7…`、含视频 `07207289…` 一致。按完整构造函数名只认前两次抽取，陌生符号和额外抽取仍须报告。两套场景分别检查玩家构建 11 例和调试构建 7 例，未复现 C-30 中偶发的正则表分歧，保留该项。

〔观测〕本次另用 §305 的后端实现运行 `id_lifetime_probe.py --suite` 和 `--check-raw`。68 份记录中 10 份无探针，58 份插桩记录两两配对。按每份的 `backend_sub` 取号逐项核对，均从 1 到 19，事件、调用点和主线程角色顺序相同。29 对订阅生命周期相符。完整对局仍有 20 对报告首处分歧，未固定调度和全部随机来源。这个结果只把首批后台订阅从这些样本的取号差异中排除。

```bash
cargo test --release --offline --locked -p gw2-rebuild --lib --no-default-features --features player-build live_client_lifecycle_truth
"$P" -B re/tools/module_registration.py --player "$L"
"$P" -B re/tools/hashmap_order_scene.py --client "$CLIENT" --check
"$P" -B re/tools/id_lifetime_probe.py --suite --client "$DEBUG_CLIENT" --out "$FRESH"
"$P" -B re/tools/id_lifetime_probe.py --check-raw "$FRESH"
```

`L` 为保留符号的 Linux 玩家库，`CLIENT` 和 `DEBUG_CLIENT` 分别为带该库和带诊断库的已导入客户端副本。`FRESH` 指向新建的输出位置，场景和编号检查在隔离回环网络执行。

## 309. 内联入队与实际投递

〔观测〕Linux 2.0.60 的队列入口是 `0x3d3530`。研究探针如果只计独立调用，会把编译器在调用方展开的入队漏掉。两种构建分别核对游戏状态管理器的 17 组源码位置、12 个事件编号和两处保留操作。无视频构建识别到 47 个外部调用点，含视频构建识别到 2 个外部调用点和 16 处内联。这是静态指令位置计数，两侧不能按次数相减来计算事件缺口。

〔逐位〕重开、移除与死亡的三组顺序中，含视频库每组有 15 次入队经过内联路径。逐次核对写者、队长变化、环形下标、全部 72 字节的写入与队尾读回，再和各自实际出队的字节逐项比对。〔观测〕跨库比较采用 §293 的事件语义和相对顺序，指针地址没有跨库比较。重连四个种子的启动消息和远端函数的 19 步处理也通过。玩家移除时释放两次查询的差异仍依 §300 单独检查。

〔观测〕同一编译差异也影响绘制探针。队伍查询可在 `get_team_overview` 读客户端或在 `from_modules` 读模块容器，三处绘制探针均检查实参。含视频构建的实体标签探针需把根节点内联写入器占用的 `0x1500` 字节计入偏移。该组只检查请求释放节点的时机，真场景另见 §294–297。

```bash
for test in state_emit_locations connection_sync_order remote_client_lifetime life_restart_order plane_stack obstacle_queue_oracle obstacle_texture_retry effect_base entity_label_lifetime; do
    "$P" -B "re/tools/$test.py" --check --player "$L"
done
"$P" -B re/tools/remote_server_lifetime.py --check --player "$L" --expect-split-remove
```

上例针对本节两份出现分开释放的构建。§300 中合并释放的历史库应去掉最后一个开关。

## 310. 离开大厅后房间行何时释放

〔观测〕Linux `0x3b0830` 处理 `exit_lan_lobby`。`0x3b33e4` 与 `0x3b340c` 经 `0x9baab8 / 0x9ba988` 调 `0x514d20 / 0x5151b0`，停用两路目录。原版隐藏大厅，原有两行在隐藏后仍存在，切换页签才依次请求释放。玩家库 `e4c9135a…` 在隐藏前就请求释放。已移除根节点两个停止操作中多出的清行逻辑，保留后端停用、页签切换和刷新时按地址移除的处理。

〔观测〕[离线对照](../tools/lobby_reentry.py)执行根命令、页签回调 `0x3f0090 / 0x3f0070`、列表处理 `0x4f90b0` 和保存在按钮上的闭包。两张表各测有、无处理器两种退出，另各测五种重进。Godot 句柄、工作线程和目录输入受控，网络连接停在调用边界。

| 重进后发生的事 | 旧行与按钮 |
|---|---|
| 同一来源的新公告先到，或额外点一次当前页签 | 两者复用，文字、人数和锁定状态随新公告更新 |
| 所选处理器已存在且目录为空 | 可见时第一次刷新请求释放旧行 |
| 所选处理器暂缺，另一页有数据 | 保留旧行，直到当前页首次刷新空表才请求释放 |
| 切换页签 | 在页签回调中请求释放 |

〔观测〕重用的闭包保存查表键。改动两张表后不刷新就点击，先查 LAN，再查 Global，都查不到便没有新请求。按键已经送入队列的请求可在隐藏后处理，先取连接请求再检查可见性。该场景使用合成表项，不能推断公网服务的连接状态。

〔观测〕[Godot 实景](../tools/lobby_reentry_scene.py)让本地 UDP 发送端先报 Seed、1 人、未锁，再报 Fresh、5 人、锁定。以退出帧为 0，核对节点实例、按钮实例、可见性、请求删除标志、离树信号和行内容。原版与修正后两种客户端在隐藏第 1、4 帧仍保留旧行。直接重进或点同一页会复用两个实例，空目录和切页在第 4 帧离树。旧库四例均在第 0 帧离树。这里的帧号由脚本安排，不代表游戏有固定的四帧宽限期。Global 的重入验证限于上述离线对照。

```bash
P=.reference/venv/bin/python
for test in lobby_reentry lobby_owner lobby_tabs vbox_update; do
    "$P" -B "re/tools/$test.py" --check --player "$L"
done
"$P" -B re/tools/lobby_reentry_scene.py --check --client "$CLIENT"
"$P" -B re/tools/lan_output_scene.py --check --client "$CLIENT" --player
```

沿用 §308 的路径，在只有回环接口的网络空间执行两个场景。调试版重跑最后一条时去掉 `--player`。旧库对照在首个脚本追加 `--previous "$OLD_LIB"`，实景改用旧客户端并追加 `--expect-early-free`。列表数据模型和离线行计划移入 [graphwar_lan_vbox_model.rs](../scaffold/graphwar_lan_vbox_model.rs)，玩家版按实景的 VBoxContainer 和按钮生命周期验收。

## 311. 玩家源码与研究接口的分离

〔观测〕`player-build` 不再编译 `re/scaffold/mod.rs`。事件编号和载荷取自 `graphwar_event.rs`，配置和录像读写各自归入使用它的模块。实际文件和注入替身共用事件追加、JSONL 和 gzip 编码，文件操作分别由 `save_game` 和 `save_game_with_storage` 负责，见 §414–415。研究区保留离线表示、脚手架、探针及旧工具名的兼容入口。[平台数学接口](../../compat/math/mod.rs)、[线程退出](../../compat/runtime/bot_workers.rs)和 [Linux 信号暂存](../../compat/runtime/linux_signals.rs) 是复原端兼容代码，不能作为原版新增文件或独立函数计数。

〔观测〕在完整仓库，普通 Linux 玩家库的 dep-info 列出 82 个 `src/` 文件和 4 个兼容文件。82 含 `lib.rs`，不含视频写入器。开启视频编解码后写入器也列入。Windows x64 使用另一套数学接口且不需要 Linux 信号文件。按 [Android 原版模块分母](../fixtures/module_denom_audit.tsv) 逐项检查，空清单、开发库、增减条目和错误的平台或视频配置都应失败。开发库仍保留 8 项 `gw2_*` 接口。另由[独立构建检查](18-build.md#试玩构建与验收)在没有研究区和旧目标文件的源码副本执行正式入口。

〔逐位〕按[构建 §4](18-build.md#4-跨平台编译windows-x86_64--android-arm64)链接玩家版的 `windows_path_probe.dll`。Wine 中同一进程比较用户提供的 2.0.60 原版 Windows DLL 和候选，求值 70 行、化简 104 行的有效字段、轨迹 224 行与原版相同。化简 `J03/J08/K01` 非常量词元的未用区原始字节不同。原版重跑与历史轨迹仍有 7 行不同，零基 208–211、215、219、223。

〔逐位〕同一个独立探针 DLL（SHA-256 前缀 `8a48fe1f`）在 Windows 11 x64 虚拟机与原版同进程执行。上述 70、104、224 行有效字段均一致，三个未用区仍有差异。原版的 224 条轨迹与 Windows 历史夹具也全部相同。与[§137](#137-windows-11-与-wine-的同机数值对照)的环境差异相符。这是用玩家 rlib 另行链接的探针。它在[独立构建验收](18-build.md#试玩构建与验收)结束后单独运行，未将其作为游戏的扩展库，也没有用扩展库执行数值探针。此项不进一步裁决 C-12。

```bash
python3 re/tools/check_player_build_isolation.py --check --build
python3 re/tools/check_player_build_isolation.py --check --build --video-codecs
# 用 64 位 Windows Python 指定两份库，在同一进程核对有效字段
python re/tools/windows_path_probe.py --original "$ORIGINAL_DLL" --candidate "$PROBE_DLL" --check-fields
```

〔观测〕客户端重排后某个 Linux 视频构建把端口通道发送端的两字分放在 `RSI/RDX`，结果指针在 `RCX`。另一构建通过 `RSI` 传入发送端地址，结果指针在 `RDX`。`result_authority_player.py` 先读被调用者指令，再核通道身份和结果。原版与复原端 `Ok(port)` 的内存判别字不相同，模拟绑定端口同为 9876。检查止于发送入口。房间后续发包及接收端重算另见 §277–279。

## 312. 改选开局对哪些批次有影响

### 312.1. 在原版房间与接收端重算两个分支

〔观测〕[复核程序](../tools/prefire_history_native.py)先核对所有预测的锁定摘要 `6df51a8c…`，再取两种选法改变了射手起点的 25 批。重新截断每份文件到该批进入计算的那一行。对每种开局，逐批装入该分支自己此前预测的弹坑。同一批各发均用这一批之前的地形。真值窗口只参与评分与结果核对，不提供发射位置或地形。

〔逐位〕19 名射手的 37 对合成输入经原版放置生成预期坐标。25 批共 34 发，其中 9 批有两名射手。两分支连同此前各批，按回放、批次与开局分支去重后共 178 批、200 发。再按起点、表达式、模式及含坑地形去重，实际调用原版房间和接收端 182 次，得到 652,191 个采样点。对照的是以下字段，点数为工作量。

- 〔逐位〕200 发的修正文本、录像起点两轴、末点横坐标和爆炸两轴均符合各自分支的预测。122 个排队弹坑按批核对圆心、半径与重数，未要求同批内顺序一致。
- 〔逐位〕目标 25 批中有 22 批的输出改变。受影响的批次共有 31 发，其中 22 发有字段变化。末点横坐标差 10 发，爆炸横纵坐标分别差 19、17 发，这三项有重叠。另外 3 批改变起点却未改动输出。
- 〔观测〕改用历史反馈的 22 批均由失配变为匹配，集中在 4 局。[匿名摘要](../fixtures/prefire_history_native.json)记录两次复跑相同的输入输出摘要 `d26b2ecd…`。整局所有批次都命中的数量仍为 257/282。

〔未知〕每发都在独立原版房间、合成对手和独立接收端重演。这组结果不验证原局的具体随机字、多人同步、伤亡、整房事件顺序或逐点轨迹。不能据此确定剩余 26 批的成因。与 §286.2 共用变量和干净浮点环境。

```bash
.reference/venv/bin/python -B re/tools/prefire_history.py --baseline "$B" --original-jobs 2 --check
```

### 312.2. 固定射手起点后还有哪些分支可区分

〔观测〕[分组工具](../tools/prefire_history_groups.py)只读已锁定的选择，用结算窗口是否完整确定报告范围。一批有多名射手时，按当批全部射手的横纵坐标位型分组。每个组至少有两种开局才纳入比较。「报文不同」指同组内至少有两种预测结果，逐项保留顺序、相对时刻与十进制拼写，沿用 §286 屏蔽绝对特效号的规则。历史包含之前各批的预测报文。

| 候选与分组依据 | 含可比组的批次 | 可比组 | 当批报文不同 | 历史报文不同 |
| --- | ---: | ---: | ---: | ---: |
| 全部开局，每批一组 | 568 | 568 | 119 | 167 |
| 全部开局，固定当批射手 | 442 | 523 | 0 | 126 |
| 全部开局，固定当批及之前所有射手 | 337 | 575 | 0 | 0 |
| 仅历史筛选后留下的开局，每批一组 | 439 | 439 | 58 | 0 |
| 仅历史筛选后留下的开局，固定当批射手 | 369 | 435 | 0 | 0 |

〔观测〕完整非空窗口共 1,080 批，筛选前后分别有 17,368 和 16,575 个分支批次。固定当批射手后的 523 组中，376 组有前序批次。历史报文不同的 126 组均有先前爆炸坐标差异，其中 85 组的排队挖洞原文也不同。用 `to_pixel` 与半径截断投影后，未见弹坑像素和排期、死亡对象和排期不同。这些比较只覆盖预测器输出。

〔推断〕在本次历史池内，继续按上述历史字段筛选，只能将一组相同预测一起保留或一起排除。不能靠这些字段单独区分同池中还活跃的分支。〔未知〕整池排除时改变回退规则是否有益，其他输入、隐藏状态与环境是否会改变结果。没有据此改动引擎或推算命中上限。

[匿名分组汇总](../fixtures/prefire_history_groups.json)省略了没有发生的差异计数。`test_prefire_history.py` 包含固定射手却有不同结果的合成对照。沿用 §286.2 的 `B`。

```bash
python3 re/tools/test_prefire_history.py
python3 re/tools/prefire_history.py --baseline "$B" --groups --check
```

## 313. 筛选后仍有多个射手起点的批次

〔观测〕沿用 [§286](#286-用前一窗口的爆炸坐标筛选开局分支) 的 `forced` 规则。1,080 批里，筛选前只可能有一种射手起点组合的 889 批错 1 批，多解降为唯一的 71 批全中，其余 120 批错 25 批。以下只分析这 120 批。起点组合取当批全部射手，完整开局还包括其他实体。

〔逐位〕[诊断程序](../tools/prefire_residuals.py)重算并锁定选择摘要 `6df51a8c…` 和所有分支的起点、报文及选择摘要 `77963085…` 后才开结果窗。批内按预测报文去重，共 182 份。逐字段保留顺序和十进制拼写，按默认评分规则去掉时钟与绝对特效号。逐份比较的判决与 Rust 评分一致。这里 182 份与 §312.1 的 182 次原版重算范围不同。程序还检查各条 `FunctionPoints` 的射手顺序，随后按同一顺序逐发出现 `FunctionActive` 与一个爆炸。

| 事后逐批检查 | 全部目标 | 其中 `forced` 失配 |
|---|---:|---:|
| 局 / 批 / 发 | 94 / 120 / 228 | 24 / 25 / 42 |
| 整局开局分支按批累计，筛选前 → 后 | 4,408 → 4,214 | 592 → 462 |
| 整个开局池未缩小的批数 | 110 | 23 |
| 恰有一种射手起点组合能匹配 | 53 | 21 |
| 多种射手起点组合能匹配 | 66 | 3 |
| 枚举的所有起点组合均失配 | 1 | 1 |

〔观测〕在错的 25 批里，每批只有一发出现字段差异。录像末点 `end_x`、爆炸 `pos_x` 和 `pos_y` 分别有 14、21、20 项不同，一发可有多项。14 批没有更早回合，8 批的涉事射手没有前次发射，其余 3 批该射手更早发过，但在剩余开局池中，这些先前不同起点给出的历史报文相同。

〔观测〕将 24 局全部 132 个完整非空窗口按局求交，另 107 批原先已经命中。有 23 局至少存在一种固定开局能让整局匹配。余下 1 局有一批枚举无解，只有爆炸纵坐标不同，两个同号 binary64 的位型相距 1,516。与前面单一起点的错批一起见 [§314](#314-房间与接收端分别使用哪套数学库)。

〔推断〕这 24 批有事后能匹配的起点，未得到发射前挑中它们的规则。**历史反馈仍为 1054/1080**。各批只比较爆炸坐标亦得到了相同的匹配集合，结论限本次 120 批，完整评分仍需其他字段。匿名[统计](../fixtures/prefire_residuals.json)及复算命令如下，`B` 沿用 §286.2。

```bash
unset GW2_SETTLE_ORDER LD_PRELOAD
python3 re/tools/test_prefire_history.py
python3 re/tools/prefire_residuals.py --binary "$B" --check
```

### 313.1. 重发位置或先前特效能区分候选吗

〔观测〕[坐标复核](../tools/prefire_observables.py)只向预测器提交 287 个开局，没有回合请求。首次计算前共 60,050 条事件。280 个多解实体中，37 个跨 tick 重发过最终位置，73 个出现过其他位置，后一组与最终位置相比总是两轴一起变化。两组可能交叠。282 个多解分量的另一值都与接收值相邻，均未出现在同局此前 `PosInfo`、障碍或死亡特效的横纵坐标中。每对候选转换为单精度后的位型相同。

〔逐位〕在原版 Linux 编解码器按同一实体固定其余字段，分别把每组候选放入 `PosInfo`、`FunctionPoints` 的起点及 `DeathEffect`。各消息各测 564 个候选位置。每组原始发送字节可以区分候选。接收再编码后，同组均只有一种字节串，对应坐标与录像字面量相同。三个远离候选的对照均能传递更改。只有 §286.1 的位置消息另经完整录像写入器。

〔观测〕再按文件顺序比较前一计算开始到下一计算开始之间的直接坐标记录，共 802 段，均已经过执行。未见新的 `PosInfo`。916 个函数起点均与相应射手开局坐标同写，418 条死亡、灰烬或火花特效均有同写的开局位置。仅凭位置重合不能断言特效归属。最后一段没有后续计算可用，不计入[统计](../fixtures/prefire_observables.json)。

```bash
.reference/venv/bin/python -B re/tools/prefire_observables.py --binary "$B" --check
```

## 314. 房间与接收端分别使用哪套数学库

〔观测〕[分端试验](../tools/prefire_math.py)复核 [§65](#65-房间终点与录像终点) 的两批。先重新枚举 §165 所有 889 个筛选前射手起点唯一的批次，加权规则仅在 `1783428287` 第 2 批失配。另一批 `1783428358` 第 0 批取 §313 唯一无解的两种起点。批次从 0 起算。截断到各自 `CalculatingResults`，保留两队共四名士兵、皮肤、坐标、半径、模式和待发射文本。第一例有 15 个障碍和 1 个由此前预测产生的弹坑，第二例有 17 个障碍。原版房间使用合成连接与实体编号。

〔逐位〕Linux 2.0.60 原版计算房间和接收器分别绑定宿主 `libm`（SHA-256 前缀 `3f8e6b51`）与 Steam Runtime sniper glibc 2.31（`5461e535`）。先固定全部分支的原版输出，再取录像评分。表内是接收端重算后保留的点数与原版录像写入器输出中不符的字段。每发比较修正文本、起点两轴、末点横轴、爆炸两轴。其余事件、绝对时间及整局压缩文件未作逐字节比较。

| 房间 → 接收端 | `1783428287` 的 1 个起点 | `1783428358` 的 2 个起点均为 |
|---|---|---|
| 宿主 → 宿主 | 4080，`end_x`、`pos_x`、`pos_y` | 3883，`pos_y` |
| 宿主 → 2.31 | 4078，`end_x`、`pos_x`、`pos_y` | 3883，`pos_y` |
| 2.31 → 宿主 | 4079，六项相同 | 3883，六项相同 |
| 2.31 → 2.31 | 4078，`end_x` | 3883，六项相同 |

〔观测〕第一例房间原始轨迹分别为 4080 和 4078 点。爆炸坐标来自房间，录像中的末点受接收端再次采样和裁切影响。第二例两端的房间轨迹均为 3884 点，爆炸纵坐标在宿主采样时仍差 1,516 个编码步长。〔未知〕原局各自使用的库、平台、处理器与开局分支。试验找到的是能产生同一组记录的配置，未给历史录像指定机器来源，也未改变三个常规驱动的计分口径。

```bash
P=.reference/venv/bin/python
M=.reference/steam/sniper-3.0.20261110.268881/x86_64-linux-gnu/libm-2.31.so
"$P" -B re/tools/prefire_math.py --binary "$B" --locate-only
"$P" -B re/tools/prefire_math.py --binary "$B" --libm231 "$M" --isolate
```

## 315. 哪次指数运算改变了微分方程轨迹

〔观测〕沿用 §314 的两批。原版 Linux 对每个候选步的第三次斜率求值、步长试算与接受点的跟踪位置分别为 `0x3c2734`、`0x3c27ce`、`0x3c28d9`。调用编号从 0 起，统计房间本次发射期间的标量数学调用，包含试算和其他数学函数。点号也从 0 起，起点为第 0 点。只改数学函数返回值，不向积分器灌入历史轨迹。

〔逐位〕只把房间的 `exp` 改为另一套库，两个方向都复现对方完整轨迹、输出报文和受测相对时刻，覆盖第一例一个开局和第二例两个开局。以下再选每例第一个分支，逐次核对参数和返回位型，仅交换特定编号的 `exp`。

- `1783428287`。首次 `exp` 结果差异在 2592，单独替换未改保存点。第 3786 点末次试算的第三次斜率用到调用 85044，两套 `exp` 对相同参数的返回相邻，首次留下不同的纵坐标。第 3793 点的步长试算次数不同，横坐标首次分开。以宿主为底，依次替换 85044、87948、90756 可复现 2.31 的采样，反向替换 85044、88284 即可。两条执行路径的调用号会随试算次数改变。
- `1783428358`。首次差异在 6638，同样没有传到保存点。第 2773 点的第二和第三次斜率用到 63452、63454，输入同为 `0x1.120e44e4c681cp+3`。两套原始纵坐标尾数末三位为 `39b` 和 `39d`，只换其中一次会得到中间的 `39c`。在两个方向上，交换分布在 8 个点的 10 次 `exp` 足以复现对方输出。全程横坐标相同。

〔逐位〕稀疏替换后还比较了每个接受点处已执行的数学调用总数。〔未知〕以上替换集合是否最小，以及被拒绝的所有中间试算值能否逐一相同。这里描述的效果限于这两例和指定的两套库。

## 316. 时钟与客户端请求如何报告结果

〔逐位〕[时钟探针](../tools/tick_return.py)对 Linux、Android 原版及修订前后 Linux 玩家库各执行 7 条正常路径，比较时长两字段、当前计数、借用字、两队列长度、事件判别字和 Tick 载荷。覆盖跨秒、计数回绕、每 60 tick 边界、环形队列折返和暂存。另各有 2 个异常停点。时长溢出尚未写状态，借用冲突则已写时长和计数，未入队。两份原版的后者都指向 `graphwar_tick_handler.rs:76:26`。

〔观测〕Linux `0x519840` 的调用点有 `0x451bd3 / 0x518297`，Android `0x40b6e0` 的有 `0x3d8fb4 / 0x40aa1c / 0x484ca0`。同样从 59 到 60，只改队首位置或切到暂存，原版 Linux 的 RAX 分别为 9、0、暂存数据地址，旧玩家库三次均为 60。在受测调用方边界内未见依赖该寄存器取得计数。复原端改从时钟字段取值。

〔观测〕[请求探针](../tools/client_request_return.py)在三份 Linux 库上各执行函数与输入回调 258 例、机器人与聊天 32 例。四个原版入口分别为 `fire_function / update_function / request_add_bot / send_chat_message`，地址 `0x516510 / 0x516ad0 / 0x516970 / 0x5172d0`。仅取直接请求，按以上顺序，有入队与跳过两种结果的样本数分别为 9 与 5、7 与 4、12 与 4、12 与 4。旧库四组的 AL 均指示是否入队。原版各组都有寄存器读数相同、入队结果不同的样本。调用点 `0x3a559c` 的一条后继路径直接返回，观测到此为止。

〔推断〕这些接口及后端加机器人转发采用 `()`。具体 Rust 类型仍未知，编译优化也可能消除未使用的返回值。开发端[请求回执](../scaffold/request_probe.rs)仅对同步追加请求检查主队列和暂存区的新区间。对发射要求出现新发射事件，旧发射和本次仅更新文本都不算成功。回执不代表服务器已接受请求。

## 317. 后端与两个房间目录的返回区

〔观测〕[Global](../tools/broker_tick_return.py) 在 Linux `0x515dc0` 中从 `0x516177` 尾跳 `0x4588d0`，RDI 指向处理器，栈顶仍是后端的返回地址。内层连接 `0x3e5a80` 才收到 24 字节的批次返回区。Android `0x407ef0 → 0x48a078 → 0x3ea0cc` 的四帧分别覆盖等待、插入、覆盖和移除。外层 X0 为处理器，X30 未变，内层 X8 才指向栈上批次。

〔观测〕每份 Linux 库执行 29 帧，含 `broker_events_truth.jsonl` 全部 24 帧。连接使用模拟收包，核对真实解码、锁序、房间表、查表和断开行为。旧库外层另用调用方的栈写出五项统计，33 个有效字节。修订后玩家库的外层传参及尾调用与原版相符，开发端仍可用 `BrokerTickSummary`。这里保留一项差异。离线模拟意外下行 `GameHeartbeat` 时，原版到达断言，复原端继续处理。未向线上目录发包。

〔逐位〕[LAN](../tools/lan_tick_return.py) 在 Linux 和 Android 原版分别对 96 次返回后的寄存器读数施加扰动，仍复现生命周期 38 行、后端帧 128 行、发布 12 行的夹具字节。〔观测〕新旧玩家库各 9 帧，其中 7 次扰动，均有 3 份各 213 字节的数据报和 2 次访问 Global。玩家版 LAN 原本已用 `()`。〔未知〕这些结果无法唯一确定被优化前的源码签名。

## 318. 从回放请求离开时的后端借用

〔观测〕[请求退出](../tools/replay_ask_exit.py)令根节点从 Replay 处理 `ask_exit_play`。Linux `0x3b410f` 先显示回放大厅，`0x3b4126` 才独占借用后端。解除静音、清空所选关卡、停客 `0x3b4197`、停服直至 `0x3b41b0` 的录像清理均在这次借用内，`0x3b41b8` 释放。旧库到停客前才借用，并在停服时重新借用，借用字依次为 `-1, 0, -1, 0`。

〔观测〕组合客户端、音频、回放槽是否存在与切屏时保持模式、改为战役、改为多人，共 24 组。后两种是人为重入对照。旧玩家库全部与原版有别，修订后均为 `-1, 0`，即使重入也不保存。只比较非视频玩家库和原版共有的步骤。常规 `exit_play` 保留切屏后按当前模式判断保存的路径，另核对 200 组及 8 组切屏前模式写入。这里替代了界面和部分后端动作，未运行真实录像编码。

## 319. 内联后的观测点与复跑

〔观测〕§316–318 以 §274 的带符号 Linux 玩家库复核。取 `02149296` 同配置构建作为可选的 `--previous` 对照，不给该参数也会验证原版和新库。普通版和视频版都跑前四项，录像退出探针单独使用普通版。

```bash
for name in tick_return client_request_return broker_tick_return lan_tick_return; do
  "$P" -B "re/tools/$name.py" --check --player "$L"
done
for name in replay_ask_exit campaign_commands bot_exit_receiver vbox_update; do
  "$P" -B "re/tools/$name.py" --check --player "$L"
done
"$P" -B re/tools/soldier_removal_entry.py --check --player "$L" --cross
"$P" -B re/tools/backend_frame_trace.py --check
```

〔观测〕编译时内联改变了三个探针的落点，分开处理。

- [停客](../tools/bot_exit_receiver.py)从退出准备页、确认断线、取消连接的命令进入，跟到后端释放。原版 27 组，两种玩家构建各 21 组。§275 的更早对照库 `f9e61752` 仍按 15 组独立复验。
- [移除士兵](../tools/soldier_removal_entry.py)分别识别弱引用处理与 `retain` 是否内联。两者都独立时，先核对回调进入 `retain` 的位置，再比对投递事件时的栈返回地址和静态调用边。两种玩家库和两份旧库各核 11 组。
- [房间行](../tools/vbox_update.py)为四种图标填入真实查表结构。原探针只替代独立取图函数，视频版内联时从空表读出缺图。新旧普通及视频版各核 12 帧、464 个观察点，另核四种缺图。后端帧跟踪的单例和矩阵也都走 `LanBroadcaster::process`。

## 320. 坐标轴从构造到首次绘制

〔观测〕[注册和绘制探针](../tools/axis_drawer_live.py)在 Linux 依次运行初始化器，从注册信息取出构造、重建和虚方法入口。`0x410f60 / 0x4142a0` 在 `0x41103e / 0x414354` 向模式字节写 3。`create` 的两种通知标记和 `recreate` 都从 `EveryUnit` 开始。尚无父节点赋值时执行 `_draw`，原版发出 102 条线，旧版从 0 开始，没有线。改动限于绘制器自身，房间枚举和关卡默认值各自保留。

〔观测〕虚方法包装 `0x4e0130` 进入 `0x4e05b0`。取尺寸时外层可变借用尚在，原版还进入一层保护。画完整网格时，在 2、84、102 次画布操作后分别从 `0x4e06df / 0x4e0832 / 0x4e0a9a` 读模式。前两次操作为变换和白色背景，接下来是 51 竖加 31 横、11 竖加 7 横、两条主轴。先前实现只在设置变换前取一次模式。

〔逐位〕逐次比较变换、矩形、直线的参数及次序。三条构造路径均跑 §57 的 8 行夹具和四组干预。另按 13 种尺寸与 4 种模式核对 1,612 条线，在 `1702 × 914` 上遍历全部 256 种模式字节。相同位置可以被不同层重复画线。

| 初始模式 | 执行哪次画布操作时改值（从 0 起） | 新模式 | 原版及修订版线数 | 旧版线数 |
|---:|---:|---:|---:|---:|
| 0 | 1 | 3 | 102 | 0 |
| 3 | 83 | 0 | 82 | 102 |
| 2 | 19 | 0 | 18 | 20 |
| 1 | 2 | 0 | 2 | 2 |

〔未知〕真实引擎是否会在这些操作中重入并改值。最后一项是控制组，画两条主轴之间没有重新检查模式。实验替代引擎方法，不计像素、可见性或屏幕刷新。

## 321. 父节点的首次赋值和可见帧

〔观测〕[场景探针](../tools/axis_assignment_scene.py)在独立网络空间、X11 虚拟显示上加载两套工程。分别记录创建、棋盘赋值、绘制器读取、所属画布是否可见和画线次数。用合成回放指定 `OnlyMain` 和 `EveryUnit`，另从战役入口进场。没有由测试脚本写入绘制器属性。

| 入口 | 棋盘第一次赋值 | 首次可见绘制的线数 |
|---|---:|---:|
| 回放 OnlyMain | 1 | 2 |
| 回放 EveryUnit | 3 | 102 |
| 战役样本 | 3 | 102 |

〔观测〕三组中棋盘赋值都早于第一次可见的坐标轴绘制。原版、`73390839` 与修订玩家库的这两列均相符。旧版的构造初值不同，在上述可见帧中已经被覆盖。〔未知〕其他入口首次绘制时的模式。此处没有做 GPU 像素等价判断。

## 322. 棋盘子节点及按钮文本的构造顺序

〔观测〕[棋盘探针](../tools/gdext_plane_initial.py)从 Linux `0x412510 / 0x414ba0` 进入构造和重建。`0x4b7380` 先创建坐标轴、实体、特效三个节点。父句柄有两次克隆检查，在第一次 `add_child` 之前就已为函数曲线表取种并推进线程计数。依次添加子节点，设裁剪和层级后，再按原顺序克隆三份子句柄，随后才准备棋盘像素。旧版先设层级再建曲线表，少了第二次父句柄和末轮三个子句柄的克隆检查。

〔逐位〕父层级依次返回 `3, -7, 9, 14` 时，坐标轴、曲线、实体和特效的最终层级依次为 `2, -6, 11, 17`。原版 `0x4b746c / 0x4b7601` 处还可见曲线层级从 1 改写为第二次读数加 1。普通和视频玩家库各核对 8 例，含两种固定父层级和 `PlayerShowcase` 独立构造与重建。〔推断〕先构造 `FunctionDrawer` 再更新层级符合这两处写入。最终字段相同的旧库也能通过只看层级的检查。

〔观测〕[按钮探针](../tools/gdext_button_initial.py)从 `0x40f820 / 0x415e80` 进入。`0x4e3e00` 在 `0x4e3e41 / 0x4e3e56` 经 `0x9ba9b0 → 0x896310`，两段文本均走零长度 UTF-8 构造，调用绑定表 `+0x250`。旧版两次走默认字符串构造 `+0x11d0`。修订版在相同顺序使用两个空串。探针另核对长按动画的未激活路径和房间列表初态。

〔逐位〕两次返回的模拟句柄依次写到 `+0x88 / +0x90`，默认时长为 500,000,000 ns。未按下时计时字段的无值编码仍有差异，原版为 `0x3b9aca00`，两种复原库是 `0xffffffff`。〔未知〕原始空串的源码拼写和真实引擎内部的分配行为。仅凭相同的时长字段无法断言长按在第 500 毫秒派发。

## 323. 按钮和动画共用一个计时起点吗

〔观测〕[按下和松开](../tools/button_clock.py)分别从 `0x4ef390 / 0x4ef6a0` 进入，另查 `pressed 0x4ef560` 与 `process 0x4e42a0`。用合成订阅者和两种动画句柄状态执行相同的 88 步。给时钟每次读取增加 1 ns，按下时按钮先读一次，有动画还会再读一次供动画使用。两侧各读时钟 36 次，调用订阅者 48 次。清除时只比较有值与无值，不比较无值的内部表示。

〔观测〕刻意把首次处理帧与按下隔开 0、1、499999999、500000000、500000001、2000000000 ns。长按文本非空且未松开的六种情况下，都在首次处理帧派发一次，两个订阅者看到的按钮计时均已清空。再过两秒没有新派发。两端监测的计时字段内只读取了 `+0x68`，未读取 `+0x50` 的时长。〔未知〕引擎何时把设备输入转成按钮信号。此处注入动画句柄，实际圆弧绘制另见 §197。

## 324. 实体绘制器五张表的初始化次序

〔观测〕Linux `0x4b3ff0` 进入初始化，`0x4b4047` 将线程内建表计数一次推进 5。本批普通玩家库也一次推进 5。视频版与旧普通版先推进 1，经精灵表数组的 `Default` 推进 3，随后再推进 1。原先的发布版归类只识别后一种形态，导致普通版 `p1_mid` 从 0 起第 16–19 项误报。现在仅在初始化入口的首处写入确为 5 时才展开为五项，保留分段、越界和逆序检查。

〔逐位〕[字段探针](../tools/hashmap_order_entity.py)直接调用初始化入口，使用模拟线程存储和种子源。对首次取种、已有种子、计数回绕三组输入，核对五处空表状态、种子两字及计数。相对输出 `+0x38 / +0x68 / +0x98 / +0xc8 / +0xf8` 分别为闭环时刻表、三层精灵表、名字标签表的首字，均依次取 `K` 至 `K+4`，按 64 位回绕。没有靠建表总数推算字段顺序。

〔观测〕调试版的模糊回溯另有一处误报。构造曲线表前，父控件复制产生的三处 `RawGd<Control>` 句柄检查占掉了摘要位置。完整栈仍含 `HashMap<u32, function_drawer::FunctionData>::new` 及 `FunctionDrawer::new`。仅在这个具体表构造前过滤已核的三种句柄帧，不替换其他构造者。重跑玩家版 11 个场景和开发版 7 个场景，主线程业务、房间与搜索线程顺序均符合既有记录。未更新顺序夹具。

## 325. 构造与绘制的复核步骤

沿用 §274 的 `P` 与 `L`，用 `73390839` 的同配置玩家库作可选对照 `--previous`，前三个探针均会核对旧行为。`CLIENT` 指向已导入且含带符号普通玩家库的独立工程，场景与建表命令在只有回环的隔离网络中运行。开发版复核将最后一行的 `CLIENT` 换成开发工程并移除 `--strict-main --all`。

```bash
for name in axis_drawer_live gdext_button_initial gdext_plane_initial button_clock hashmap_order_entity; do
  "$P" -B "re/tools/$name.py" --check --player "$L"
done
"$P" -B re/tools/axis_assignment_scene.py --static --client "$CLIENT"
"$P" -B re/tools/axis_assignment_scene.py --check --expect-aligned --xvfb --client "$CLIENT"
"$P" -B re/tools/hashmap_order_scene.py --check --client "$CLIENT" --strict-main --all
```

〔观测〕本批还复查两处内联的引擎调用。名字标签跟踪保留了场景实例化到子节点挂接之间的真实类型转换，检查标签和节点两次类型判断。障碍精灵参数转换若内联到 `ExAddChild::new`，就在该边界检查精灵，模拟构造参数，再核对 `add_child_full`。该替身无法单独证明转换器内部行为，纹理实际回读仍见 §297。

## 326. 玩家页商品查找和档案写入

〔观测〕[商品缺项探针](../tools/grid_item_lookups.py)在建表时分别让三张纹理和两个前景按钮查找失败。原版 Linux 五处均经槽 `0x9ba870 → 0x925410` 进入 `unwrap_failed`，报 `Option::unwrap()` 取到 `None`。旧玩家库走 `expect_failed`，打印商品名或 `Button`。现已对齐五处取值。下表统计发生失败时，已完成设置并插入的项数。资源查找、按钮、场景和订阅使用替身，不能据此断言完整发行包会缺少这些资源。

| 故意缺失的项 | Linux 调用点 | 已插入 |
|---|---|---:|
| `pink` | `0x4f721b` | 1 |
| `blue_eyes` | `0x4f6446` | 16 |
| 第一件脸部商品的 `Button` | `0x4f6dd9` | 15 |
| `mohawk` | `0x4f6b06` | 32 |
| 第一件帽子商品的 `Button` | `0x4f7039` | 30 |

〔观测〕[玩家页实测](../tools/player_profile_scene.py)使用相互隔离的用户目录，启动原版和导入过资源的 Godot 客户端。每次比较 44 个编辑或档案状态、三次各 42 个图标。插入拉丁字母或 `Ω` 时按下和松开都先看到新文本，档案和相应回调稍后更新。退格在按下时已经写档。直接设置 11 字符文本没有写档，输入第 12 个字符后写入，再输第 13 个没有变化。锁定时可以预览，未见这次点选写档。重新进页后再次点选，检查文件中的姓名和三项装扮。两种 Linux 工程分别与原版一致。这里的 42 项是图标检查，按钮注册次数见[玩家页点选](16-client.md#112-玩家页点选和重新进页)。

## 327. 准备页在收包和出队之间读到什么

〔观测〕[收包顺序探针](../tools/setup_receive_order.py)把相同的帧交给两份 Linux 库。模拟套接字和节点，执行实际的接收、远程分派、本地回调与行刷新。19 次刷新覆盖先到队伍、先到玩家、换队、同号重加及真人和机器人姓名延迟。最后一个字节尚未到达时，两条分包样本的接收缓冲分别保留 47 和 52 字节。此时第二队已经有行，不写名字。补全后在同一行写入姓名。回收的 [Team 1](../recovered-src/team1_entry.tscn) 和 [Team 2](../recovered-src/team2_entry.tscn) 行初始均未给姓名标签设置文本。

〔观测〕已有第二队玩家 72304。用 `14 / 13 / 24 / 60` 分别表示移除、玩家信息、队伍和姓名。对下列三种时序，每行只在最后刷新一次界面。Linux `0x45a144` 前的接收调用进入 `0x3e2830`，本地出队见 `0x3d3630`，准备页处理见 `0x4d3180`。收包就地更新玩家、队伍和姓名，移除由出队后的回调执行。

| 每拍接收的消息 | 该拍本地出队顺序，省略开头的 Tick | 刷新所见 |
|---|---|---|
| 同拍 14、13、24 | 14、13、24、25、6 | 重加数据被随后的移除回调清掉，旧行请求释放 |
| 一拍 14，下一拍 13、24 | 14、25、6 和下一拍的 13、24 | 复用旧行，查询但不写姓名 |
| 同拍 14、13、24、60 | 14、13、24、60、25、6 | 仍请求释放，之后单独再建玩家并分队时仍缺名 |

〔未知〕以上未还原玩家现场每次读取的分包和帧间隔。两条模拟姓名分包路径均未写入 `Player 72304`。旧行没有写入的场合也不能断言标签为空。

## 328. 回放事件的分派时刻和待机环

〔逐位〕[回放和圆弧对照](../tools/ring_replay_cadence.py)检查三份冻结回放的压缩文件指纹。原版 Linux 从 `0x4b2890` 绘制，经 `0x519530` 读取含小数的时钟。按实体核对弧、箭头、颜色和顶点，保留同一实体各段顺序，跨实体的散列表遍历顺序不作比较。普通玩家版与视频版分别通过下列检查。两版使用相同样本。

| 路径 | 绘制对数 | 弧 | 箭头 |
|---|---:|---:|---:|
| 同步前后，逐事件及整批出队 | 18 | 108 | 54 |
| 预置模式和首次载入之间绘制 | 6 | 36 | 0 |
| 死亡及撤回轮次 | 4 | 27 | 3 |
| 播放、快进和三次回退 | 15 | 78 | 0 |

〔观测〕前三项按指定时刻取完整的到期前缀。回放 `1782642582` 中第 109、110 条事件与第 43、44 条的 JSON 相同，序号从零开始。前一对实际在 26839 刻，后一对在 26819 刻。26820 刻的测试只分派到第 108 条，防止误把内容相同的未来事件提前。合成的两条轨迹通知和同步状态还区分了两种排空顺序。原版整批后出队时待发名单为空，若擅自在每条后出队则留下 `107、111`。

〔观测〕开局会提前闭合吗？回放 `1783413812` 的第 42 条消息先进入等待函数，第 47 条才通知同时回合。第一发来自士兵 180469，在第 100 条、511913 刻。若从全新客户端处理这组消息并插入绘制，待发名单只有 180454。180469 在 511540 刻已有闭合起点。511580 刻的三段弧各约 2.147 弧度，均已超过三分之一圆。若在输入这段回放前预先派发相同的第 47 条，两名士兵都在待发名单，511580 刻的三段弧各约 1.047 弧度。两端都要等 180469 提交后才为它记起点。这里手动插入了普通回放导航可能跳过的绘制。

〔观测〕最后一项使用原生回放播放器推进 `1783413812`，另核对了 544 条分派记录。〔未知〕上述对照保留了受控时钟、随机初值和引擎替身。没有比较屏幕像素，也未重建交叉模式网络对局当时的到达时序。

## 329. 音效出队和回拨时的轨迹播放器

〔观测〕[音轨生命周期](../tools/audio_track_lifetime.py)使用 Linux `0x4bfe10` 和两种玩家库各自的处理入口。给四个士兵 210 至 213 各一条在 100 刻激活的轨迹，点数分别为 214、321、427 和 534。模拟播放器没有可写样本，执行真实的活动查询、保留、删除及一次性音效队列处理。31 次回调或处理的 285 个记录点相符，包括启动和释放请求、句柄、到期刻、基准刻及引用计数。比较时各自解释空的暂停时刻。

- 101 刻处于暂停状态，首次处理仍收到四个轨迹启动请求。另有四个 pop 和两个已到期特效，只启动首个 pop。五个其余到期项请求释放，未来项保留。重复处理同刻没有新启动。
- 108 刻移除 210 的音轨。随后两次模拟无客户端时，另三条轨迹仍保留。进入 `Setup` 时清一次性队列。再次在 105 刻处理，210 新建，以 105 为基准。另三条沿用原句柄和基准 101。
- 从 107 刻回拨至 103 再恢复，四条都保留，210 的基准仍是 105。112 刻启动未来项。若先走到 118 刻，让四条轨迹全部移除，再从 100 推进至 107，四条都会重新创建。

〔未知〕这是指定回调和时钟的比较，未核对真实检查点能否串出全部时刻，未测设备缓冲、波形或扬声器输出。

## 330. 界面测试和玩家库的边界

〔观测〕[构建输入检查](../tools/check_player_build_isolation.py)在开发库里逐一检查坐标轴、战役预览和存档、函数输入和编辑缓冲、节点遍历、准备页、障碍绘制、对局页及玩家页的离线文件。普通和视频玩家库均禁止整个 `re/`。测试程序可以自行编译所需模型，库的依赖清单单独检查。干净副本构建仍按[§311](#311-玩家源码与研究接口的分离)验收。模型通过回归不增加原版入口的证据等级。

〔观测〕重跑[节点查询](../tools/node_query_pair.py)，两份 Linux 玩家库的 36 处调用和 3 处尾跳分别展开成 55 条和 57 条路径，均覆盖原版 51 条。普通构建有两个遮罩和两个平台相册的附加路径。视频构建有两个来自 `process` 的 `publish_media` 调用，各自到达两处相册查询。`42e2ec83` 的两种库还分别保留函数输入宿主的独立 `set_fx_button_icon_mode`，各多一条根节点查询。完整路径对比要求这个独立入口存在时确有对应路径。未据静态路径数推断玩家点击时的调用次数。此为调整[相册查找范围](#367-相册节点的查找范围)前的计数。

〔观测〕本次优化构建还把障碍更新并入 [`GraphwarPlane::process`](../tools/plane_stack.py)。[队列探针](../tools/obstacle_queue_oracle.py)沿矩形迭代位置检查实参来源、复制及更新范围。[纹理重试](../tools/obstacle_texture_retry.py)在独立入口仍检查返回寄存器，内联时只检查实际可见的状态、像素和调用。没有为测试强制关闭内联。

〔观测〕[客户端请求](../tools/client_request_return.py)保留 §316 的首套布局，再轮换 16 个按 16 字节对齐的处理器地址低字节。每套均执行 32 次机器人与聊天请求。旧库共 544 次仍能以 AL 读到入队标志。本轮优化库会在部分未入队时留下处理器指针。改变地址就能改变 AL，主队列、暂存区、借用和所有权检查仍然相同。不能要求不同编译结果在单一地址下产生相同的寄存器残值。

### 330.1 复跑

沿用 §274 的 `P` 和 `L`。`CLIENT` 指向含自备资源和已导入库的工程。最后一个 Python 命令在仅开放回环的独立网络运行，普通和开发工程各一次。节点查询若使用旧库，可用 `--source` 指明对应版本的 `src/graphwar_nodes.rs` 校验空窗口报错位置。

```bash
for probe in grid_item_lookups setup_receive_order audio_track_lifetime ring_replay_cadence \
             client_request_return plane_stack obstacle_queue_oracle obstacle_texture_retry; do
    "$P" -B "re/tools/$probe.py" --check --player "$L"
done
"$P" -B re/tools/node_query_pair.py --check --cross --player "$L"
"$P" -B re/tools/player_profile_scene.py --check --client "$CLIENT"

for flags in "" "--features gdext-bindings" "--features player-build" \
             "--no-default-features --features player-build"; do
    cargo test --locked --offline -p gw2-re $flags --test gdext_ui_layout_truth \
        --test play_screen_ownership_truth --test play_text_truth --test weak_caller \
        --test setup_control_ownership_truth --test graphwar_nodes --test misc_modules \
        --test campaign_data --test campaign_control_truth --test play_control \
        --test graphwar_function_input
done
```

〔观测〕以上 11 个集成测试目标在四种配置分别通过。若把整个 `gw2-re` 的测试都指定为玩家特性，仍有测试依赖研究接口。用 `cargo check --offline --locked --tests --features player-build -p gw2-re --keep-going --message-format short` 比较报错的目标集合，`42e2ec83` 有 138 个，本批有 130 个，后者是前者的子集。全量回归用默认配置和 `gdext-bindings`。

## 331. 线条节点的回收顺序

〔观测〕只看帧末缓存，旧玩家库和原版都是空表。把观测点移到 `queue_free` 入口，Linux 原版首次回收时还能读到士兵 210、句柄 1 和写入点数 299，调用参数正指向 48 字节桶内偏移 8。旧库已经删除表项。现按原版顺序申请释放、再出表，研究用计数移到调用者。五份原版映像的 15 条查找与删除路径、两种时钟的正负对照见[线条揭示与淡出](16-client.md#695-普通与微分方程轨迹的首末点和淡出)。

〔观测〕`EffectDrawer` 和 `EntityDrawer` 的离线测试常量、阶段解码、模拟节点和诊断方法归入 `re/scaffold/`。以下两组使用 Linux 2.0.60 和实际玩家库，替换外部时钟及 Godot 接口。画布调用和节点操作只证明引擎收到的参数，不能证明最终屏幕像素。

## 332. 特效步进、回拨与清场

〔观测〕[特效组探针](../tools/effect_group_lifetime.py)在 Linux `0x4e25b0` 安装订阅，进入 `0x4e2d50` 收到特效，实际执行 `process`（`0x4e2f80`）、`draw`（`0x4e1520`）和清场（`0x4eb2c0`）。起点为 100 的第 31 组在 99 收到，107 首次处理时画 64 条线。只把时钟拨到 108 仍画线。再在 108 投递一次 Tick 才变成 64 个圆。回拨到 99 不会把圆还原成线。

〔观测〕769 不画圆。回到 768 提交的圆透明度为 0，再回到 767 浮点位型为 `0x3c3f2580`。770 暂停时跳过到期检查。回到 106，旧组重新可见，新组 32 的起点是 120，此时清场会释放旧表，但仍保留待处理的 32。到 129 首次处理 32 时直接画圆。789 不再画圆，790 回收该组，回拨到 129 也不再出现。

〔逐位〕每端 14 次处理、15 次绘制、1 次清场。分别比较 17,196 字节画布参数、28,864 字节粒子字段和 440 字节组字段，包含同一组在不同刻的多次采样。每端在 `ThreadRng` 缓冲区注入相同序列，核验 384 次 64 位读取，Linux 原版读指令为 `0x47f720`，玩家库兼容抽取内联的情况。暂停标记分别取自各库。〔未知〕这组人为回拨能否在正常界面发生，未验证自然随机流与缓冲区重填。

## 333. 阵亡、复活与同号重加

〔观测〕[实体精灵探针](../tools/entity_sprite_lifetime.py)执行原版解码、分派和排空（`0x5041b0`、`0x3e2830`、`0x3d3630`）再进 `EntityDrawer::process`（`0x4b4b60`）。实体 107 在 80 阵亡时三层精灵立即隐藏，名字标签单独淡出。〔逐位〕死亡后 59 刻，标签透明度为 `0x3c888889`，第 60 刻直接隐藏，未写零。142 复活时仍用原来的三层精灵，新标签透明度为 `0x3f800000`。

〔观测〕205 移除实体，依次对身体、脸、帽子、名字请求释放，每次调用时对应表项仍在（返回点 `0x4446d1`、`0x4444e1`）。207 重加时四个节点都是新实例。若 269 移除并同号重加，中间没有绘制器处理，排空方式也影响结果。

| 事件调度 | 269 及 270 的结果 | 每端排空 / 处理 / 有序观测 |
|---|---|---|
| 每条事件后排空 | 坐标、翻转和姓名已更新，精灵沿用旧纹理 | 72 / 30 / 294 |
| 每批注入后排空一次 | 位置和外观数据都消失，四个节点请求释放 | 20 / 30 / 274 |

〔观测〕两端按同一调度逐项相符。单独补名字时，死亡实体在 277 就建立淡出标签，存活实体在 340 尚未建立，341 收到位置更新才建立。〔未知〕正常房间是否会发生同帧同号重加。不能据此改变相邻帧重加时的行为。

`PLAYER` 为保留符号的 Linux 玩家库。复跑 §332–333 时使用各自的真实输入序列。

```bash
for probe in effect_group_lifetime entity_sprite_lifetime; do
    .reference/venv/bin/python -B "re/tools/$probe.py" --check --player "$PLAYER"
done
```

## 334. 同步期间补交与战役回合上限

〔观测〕[战役探针](../tools/campaign_late_input.py)为每关建立两个独立的服务端，分别执行 Linux 原版及玩家库。在固定熵输入下握手、建人，按 `0x452400..0x452419` 的参数进入 `0x499740`，按实际 `TurnInfo` 安排射手。人类玩家首发 `x/`，在同步期间补交 `x/2`，下次轮到该玩家再正式交 `x/2`。其余发射均为 `x/`，包括由脚本代替电脑提交的 13 发。无上限关只运行到人类第二次出手结算。未运行 AI 搜索，省略部分空 tick。

〔观测〕21 关中，更新与提交都进入 `0x3dee00`，先到 `0x475f50`，再到 `0x4754c0 → 0x3caa20`。等最后一人提交才经 `0x470eb0 → 0x3c2bc0` 计算，逐人进 `0x3c2530`。进入同步后补交仍能抵达更新和提交入口，但没有再计算、采样或发包。确认走 `0x472470`。其中 `level_1` 的首发只留一点，第 125 刻计为一回合。第 126 刻重新交 `x/2` 生成 1,922 点。`level_7` 第 125 刻就到上限了。

〔观测〕94 个回合结束时，83 次进入 `0x475db5` 换人，再由 `0x475dc6 → 0x4780c0(2)` 回到等待，收到 `EndOfTurnInfo{0,TimerInf}`。另 11 次双方仍有存活实体但已到上限，回调在 `0x475bac` 直接写阶段 6，`0x475be8` 广播，`0x475c14` 写胜方 1。此处没有跳到独立的 `0x4780c0`。不能用独立入口的调用次数统计全部状态转换。

〔逐位〕98 发、39,731 个坐标对和 3,335 帧下行消息（213,246 字节），逐批核对轨迹、线上字节、计数、状态及回合前后各 600,000 字节掩膜。未决胜方先校验各自的复位值，再按语义比较，已决值直接比较（见 §118）。〔观测〕4,045 条事件的解码字段与顺序一致。每发都只留一点的 74 回合均未改变障碍掩膜。

## 335. 同一刻改式与最后一人提交

〔观测〕[普通双人房](../tools/match_late_input.py)用两条内存字节流走服务端收包、解码和排队。房主移除多余士兵，双方各留一名。固定初始散列键 `(4,78901)`，第 5 刻两人都填 `x/`，只有甲提交。第 6 刻甲发更新，乙发提交。交换甲乙所属连接，直接记录同一刻内的派发顺序。甲先改式时 `0x475f50 → 0x455e30` 写入新文本，待发列表仍只剩乙。乙先提交时 `0x4754c0 → 0x470eb0 → 0x3c2bc0` 已启动计算，随后改式未写入。

| 第 6 刻的派发顺序 | 甲更新 | 本回合甲的原文及点数 | 下回合不更新直接提交 |
|---|---|---|---|
| 甲 90 先改，乙 89 后交 | `x/2` | `x/2`，1,917 | `x/2`，1,968 |
| 同上 | 空串 | 空串，3,091 | 空串，3,095 |
| 乙 90 先交，甲 89 后改 | `x/2` | `x/`，1 | `x/`，1 |
| 同上 | 空串 | `x/`，1 | `x/`，1 |

〔逐位〕4 组 46 步共 956 帧、62,774 字节，10,083 个碰撞后坐标对和方向标记。两端逐项一致，两组来迟的更新连下行字节流也相同。〔观测〕548 个事件的解码序列一致。下一回合只发提交用于检测迟到更新是否延期。〔未知〕真实键盘和网络上的到达次序及概率。

```bash
for probe in campaign_late_input match_late_input; do
    .reference/venv/bin/python -B "re/tools/$probe.py" --check --player "$PLAYER"
done
```

## 336. 终局广播前后的两次存活检查

〔观测〕[回合末探针](../tools/end_turn_scans.py)从 Linux `0x4759f0` 的回调观察到，`0x475a72` 调 `0x473520` 先决定是否结束。终局时先写阶段、发通知、在 `0x475bee` 归还队列借用，随后 `0x475bf6` 再调一次 `0x473520`，按第二次结果写胜方。继续游戏的两组只扫描一次。两库各 8 组共 14 次扫描、28 次生命读取、17 次队伍查询，6 组走终局。生命查询只借用生命表，查队伍时两张表均为共享借用。发布阶段事件时事件队列为独占借用，两次扫描都不持有该借用。

〔观测〕通过两库各自的 `set_alive` 安排初态。上限耗尽且双方仍活着时第二队胜，仅一方还活着时该方胜，双灭时平局。最后一回合清靶仍由第一队胜。另一组人为对照在**第二次扫描入口**才清除第二队生命位，胜者从第二队改为第一队。此项用于判别读取时刻，未观察到正常游戏中有这种插入操作。

〔推断〕原版 `0x475e21` 与 `0x478247` 的行号锚均为 `0x9592d8`（`src/graphwar_game_state_manager.rs:256:26`），符合 `set_state` 在结算回调中内联的解释。保留两次读取，未将结果缓存合并。

## 337. 同下标的两发怎样读地形

〔观测〕[双端临时掩膜探针](../tools/simultaneous_crater.py)执行 Linux 原版和玩家库的回合结算。求解器 `0x3c2c2d` 经槽 `0x9bacb8` 再读当前士兵。外层推进采样下标，内层推进路径，`0x3c388e` 查格，撞墙后马上在 `0x3c3957 → 0x3f11e0` 画空圆。Android 原版 `0x3b57e8 → 0x499d7c` 读当前士兵，`0x3b6090..0x3b6098` 查格，`0x3b60f4 → 0x4251e0` 画空圆。Android 这里只核对了指令。

〔观测〕基本组固定两名参战士兵 71、74 的位置与回合，另外两名士兵没有置活或加入轮转。两人输入 `0`，位置 `(-4,0)` 和 `(4,0)`。圆心 `(0,0.8)`、半径 0.8 时，右侧在下标 395 撞墙，左侧穿过，最后左胜。圆心左移 0.05 后先碰墙的一方和胜方都交换。右侧改到 `(4.05,0)`，圆心还在 `(0,0.8)` 时，双方首次遇到原墙的下标均为 401，但分别在第 495、505 列。先读者见 194，后读者见 255。仅交换两人提交顺序没有交换胜方。

〔逐位〕基本组 13 对，45,395 次临时掩膜读取、1,051 条事件。另两对用 `--same-coordinate` 精确重合同一个格，共 4,936 次读取、226 条事件。分别比较点列、格号和格值、挖洞位置、掩膜、死亡排期与结果。第二组先移除 72、75，固定地图再调 `start_game`（`0x46f690`），由实际换人过程产生 `TurnInfo`。

令 `d = 0x1.20000000000c0p+1`，士兵 71、74 分别在 `(12−d,−d)`、`(12+d,−d)`，输入 `-abs(x-12)`、`-abs(x+12)`。障碍中心 `(12,0.8)`，半径 0.8。不能把 `d` 舍入为 2.25。首次写入前只替换回合表的散列键。两次出场数组均为 `[73,70]`，`FunctionFire` 均为 `[71,74]`。

| 回合表键 | 当前士兵和检查顺序 | 停在下标 300 | 胜方 | 结束刻 |
|---|---|---|---|---|
| (141, 45678) | 74、71 | 74 | 第一队 | 307 |
| (69, 45678) | 71、74 | 71 | 第二队 | 316 |

〔逐位〕下标 300 的两个点均为 `(12,+0)`，小端字节 `00000000000028400000000000000000`。第 601 次读格 300740 得 0，挖洞后第 602 次读同格得 255。〔观测〕两发在 180 激活，190 才在主掩膜挖洞。先撞墙者又在对方路径的下标 553 中弹，198 死亡。〔未知〕正常随机地图产生相同坐标的概率。该对照没有模拟握手与开局表决。

```bash
.reference/venv/bin/python -B re/tools/end_turn_scans.py --check --player "$PLAYER"
.reference/venv/bin/python -B re/tools/simultaneous_crater.py --check --player "$PLAYER"
.reference/venv/bin/python -B re/tools/simultaneous_crater.py --check --player "$PLAYER" --same-coordinate
```

〔观测〕复测说明。玩家库的路径数组基址出现过 R12 和 R13 两种分配。`simultaneous_crater.py` 按判空分支两侧的长度比较、取点、取所属士兵三处指令选寄存器，均用 R14 作点下标。未知指令排列直接拒绝。普通、视频两种构建分别复跑，两个同坐标样本的输出与 `40b11d62` 逐字节相等。

## 338. 输入框在换人和回拨时读了什么

〔观测〕Linux 2.0.60 的 `ILineEdit::process` 在 `0x4fd4a0`。`0x4fd7cb..0x4fd7ef` 检查等待状态与回合号是否变化，`0x4fd7f3` 清候选，`0x4fd7ff` 取行动集合。活动士兵的判别位和值分别写在 `0x4fd96b` 和 `0x4fd97c`，`0x4fd974` 写的是临时栈槽。旁观路径在 `0x4fdb9c` 查式子。本地持有者先在 `0x4fdc06/16` 记回合，再在 `0x4fdc25` 查式子。

〔观测〕本地先禁用再启用编辑（`0x4fe112/0x4fe14c`），`0x4fe183` 请求焦点，`0x4fe1d2` 延迟刷新。旁观路径禁用编辑、移光标、延迟刷新并请求重绘（`0x4fde93..0x4fdf29`）。真实输入控件直接执行这两条路径，离线宿主和步骤模型留在研究区。视频库的根节点在后台和加载器字段前多 `0x1500` 字节，探针根据视频写入器符号布置两个字段。

〔观测〕`input_turn_transitions.py` 用真实客户端分发事件，复用同一输入框，包含回放前进与后退（`0x3d68b0/0x3d6bb0`）。普通、视频两份玩家库各与原版比较 73 帧，每侧 1,140 个观察点。另有两次候选顺序受随机输入影响的试验和各自的复位帧，单独判据检查，不计入逐帧配对。引擎调用在边界记录，不能证明窗口最终取得键盘焦点。

〔观测〕在 Linux Godot 4.7.2 运行 `function_turn_scene.py --check --multiple --trace-debug`，原版与开发库各记录 6,062 次调用，覆盖 9 个构造场景和 81 份冻结回放。用未剥符号的开发库才能在两边追踪实际调用。普通玩家库不传 `--trace-debug`，只比较可见字段与原版的调用约束。

```bash
P=.reference/venv/bin/python
"$P" re/tools/input_turn_transitions.py --check --player "$PLAYER"
"$P" re/tools/input_signal_lifetime.py --check --player "$PLAYER"
"$P" re/tools/function_turn_scene.py --check --multiple --trace-debug --client "$DEBUG_CLIENT"
```

## 339. 死键与输入事件的所有权

〔观测〕Linux `gui_input` 在 `0x4fedde` 克隆传入事件，`0x41d283` 经 `0x9bb2f8` 调 `init_ref`，随后在 `0x4fedeb` 转型。非键盘、死键和其他键盘路径分别在 `0x4fee27/0x4feff7/0x4ff2a3` 归还引用。按键标签 94、Unicode 为零、按下且非重复时，`0x4fef7a..0x4fef89` 直接传长 1 的只读 `^` 给 `0x4f4320`。`²` 则产生拥有存储的 `^2`。现在保留原事件到分派结束，用借用文本传递单独的幂符号。

〔观测〕`input_ime_pair.py` 跑原版指令、普通与视频玩家库。471 条夹具和额外 23 条覆盖 426 次忽略、54 次转换、12 次非键盘和 2 次死键。核对引用、分配、插入文本和接受事件的先后。`40b11d62` 两份旧库用 `--previous` 验证旧路径。`keypad_dispatch.py` 另核对屏幕按键的接收者和字符串。这里注入的是事件，操作系统输入法如何生成事件仍属未知。

```bash
"$P" re/tools/input_ime_pair.py --check --player "$PLAYER"
"$P" re/tools/input_ime_pair.py --check --previous --player "$OLD"
"$P" re/tools/keypad_dispatch.py --check --player "$PLAYER"
```

## 340. 长公式的光标、广播和历史

〔逐位〕Linux Godot 4.7.2 的固定房按脚本插入文本并触发编辑、提交信号。32 组中每组先发更新，提交再发更新和发射，两端 96 条请求逐字节相同。含 216 个表情的 867 字节文本末列是 219，含 220 组汉字及组合符号的 1,103 字节文本末列是 443。最长样本为 4,024 字节。固定房不计算弹道。

〔观测〕两端另各自创建有两名玩家的本机房，逐条检查 35 条等待期记录、历史文本和服务端事件。两条 4,023 字节的文本在该局三位数士兵号与其余字段下各得到 4,096 字节的 `FunctionInfo`。换短式后再准备，在另一人发射前把原文改到 2,007 字节。双方提交后按本局实际偏移分别核对原式、修正式和历史。偏移长度和显示顺序可随局面变化。最长的两个等待样本没有提交计算，不能从这些报文推出通用字符上限或长式结算一定成功。

在仅有回环接口的隔离环境中使用已导入、已部署的项目副本复跑。

```bash
"$P" re/tools/input_room_live.py --check --client "$CLIENT"
"$P" re/tools/input_room_long.py --check --client "$CLIENT"
```

## 341. 曲线点列和激活时间的两次查表

〔观测〕Linux `GraphwarPlane::draw` 先在 `0x4b6339` 取含淡出的活动 ID，再按 ID 加锁。缺点列、缺键或空表走 `0x4b6686` 解锁并继续。取到点列后才读激活时间。第二次查找失败或字段为空时，`0x4b677e/0x4b679a → 0x4b6ba3` 通向 `Option::unwrap`，位置记录为 `src/graphwar_plane.rs:110:95`。旧实现同时查询两个字段，任一缺失都跳过。

〔观测〕`curve_lookup_order.py` 在收集前和再次持锁后分别注入六种状态，核对原版及普通、视频玩家库的活动 ID、查表次数及停止位置。`40b11d62` 的两份旧库各有四项差异，均位于收集后。普通输入在最初收集时已筛掉不完整项。实验停在错误入口前，未运行异常展开。〔未知〕正常帧间是否能产生这样的中途变化。

〔观测〕四个原版构建的绘制调用者均未消费三项更新的返回数据。顺序为变换、追加点、写淡出色。Linux 写入累计长度后寄存器的值随路径而变，未增长时无归零保证。淡出把 `f64` 缩为 `f32`，未见构造可选值。〔推断〕三个真实方法采用单位返回值，诊断从实际表项、写入数量和颜色恢复观测。机器码不能唯一确定作者的 Rust 签名。

| 原版 | 变换调用 | 追加调用 | 淡出调用 |
|---|---|---|---|
| Linux x86-64 | `0x4b6147 → 0x499050` | `0x4b69ec → 0x498c70` | `0x4b6a0e → 0x4992b0` |
| macOS x86-64 | `0x150896 → 0x169500` | `0x15116b → 0x169130` | `0x15118c → 0x169750` |
| macOS arm64 | `0x12d07c → 0x15efa4` | `0x12d750 → 0x15ec4c` | `0x12d76c → 0x15f1b4` |
| Android arm64 | `0x4bc808 → 0x390e90` | `0x4bce80 → 0x390b40` | `0x4bce9c → 0x3910a0` |

```bash
"$P" re/tools/curve_lookup_order.py --check --previous "$OLD"
"$P" re/tools/curve_lookup_order.py --check --player "$PLAYER"
"$P" re/tools/function_draw_reveal.py --check --player "$PLAYER"
```

## 342. 区分接入取号、发射消息与探针中断

〔观测〕在原版 Linux 2.0.60 和本轮输入框构建对照时，出现两次取号顺序摘要不同。原始摘要和保留下来的窗口见 `re/fixtures/room_order_cases.json`。两例仍用此前的严格真值复跑，各自通过。`--wire-only` 仅免去优化玩家库内部的取号观测，原版仍需与历史逐行相符。

| 样本 | 直接记录 | 在既有两个重订阅窗口内复算 |
|---|---|---|
| `bot_opening_scene.py` 第 3 例 | 〔观测〕原版接入 217、449。第一房没有命中，下一士兵 451。同场通知相符，原版与历史首差在第 3 行偏移 2690 | 〔逐位〕按该例爆炸与移除记录替换首房效果类别，将接入 228 提前至 217，得到原版该次摘要 `a5d12d23…` 和报错窗口 |
| `paired_turn_scene.py` 第 2 例 | 〔观测〕两端的规范化房间记录、移除顺序及末值 460 相同，原版取号摘要 `80d14b0d…`，开发库 `b4950702…` | 〔逐位〕以 `g4c_paired_1turn` 为基准，各 459 个条目，取 228、450 与 209、450 分别重现两份摘要。〔推断〕第一房接入跨过 19 次主线程重订阅可以解释该次差异，未留存该次接入号 |
| `bot_opening_scene.py` 第 1 例，§530 复核时 | 〔观测〕两端第一房 158 条通知、第二房 142 条，下一士兵 451、末值 461。仅取号摘要不同。原版 `e80aeb01…` 符合历史，调试库 `382fc594…`。同库复跑四组通过 | 〔逐位〕各 460 个条目，228、449 与 228、444 分别复现摘要。〔推断〕第二房接入提前 5 次可解释差异。未记录当次接入号，无法归因至变异代码。后续若同场不符，在释放临时轨迹前输出两端接入号和首个不同取号 |

〔观测〕每个窗口允许接入发生在 19 次订阅之前、之间或之后。每例两房的 400 种组合中，每份记录只有一个匹配。此范围来自 `id_lifetime_analysis.py` 的接入与重订阅区间。不能由匹配唯一性排除其他调度和类别变化。`room_opening_scene.py` 对本地连接号归一化。房间记录相符也不能说明原始连接号相同。

〔观测〕C-29 的清空输入和机器人提交涉及命令及通知，和本次仅取号不同分开跟踪。现在两份样本均采集完毕后再诊断与历史的差异。取号按原子返回编号排序，发生差异时报告首尾位置、类别窗口和各角色内部顺序。消息只输出必要的字段、空串标志和探针时间，不回显聊天正文。时间为进程内相对值，无法用来排列两个进程事件的因果。严格同场和历史检查保持不变。

〔观测〕对 C-30 另跑 `--p1-tail`，记录第一房解析和发射相关调用。开发库与玩家库各一次，均匹配服务端 137、140 项和主线程业务 402 项。未重现此前差异。此前 `40b11d62` 开发库的一次运行在四个场景通过后，于下一场 `p4_same_room_skip` 的复原侧输出信号 11，缺少末尾轨迹。相同库重跑七场通过。〔未知〕首次中断的调用点和原因，见 C-31。后续失败时保留阶段、脱离原因和是否收到崩溃通知，Frida 脱离通知不能证明退出码。

在隔离回环中用已部署的两份项目复跑实机场景。首条统计复算可离线独立执行。

```bash
"$P" re/tools/room_order_cases.py --check
"$P" re/tools/paired_turn_scene.py --check --explain-order --client "$DEBUG_CLIENT"
"$P" re/tools/bot_opening_scene.py --check --wire-only --client "$CLIENT"
"$P" re/tools/hashmap_order_scene.py --only p1_mid --p1-tail --check --client "$DEBUG_CLIENT"
"$P" re/tools/hashmap_order_scene.py --only p1_mid --p1-tail --strict-main --check --client "$CLIENT"
```

## 343. 截图提示到期后怎样恢复公式

〔观测〕Linux 2.0.60 的截图命令在 `0x3b1ff2` 写入一帧倒计时。权限请求返回假时，`0x3b202e` 至 `0x3b215a` 经日志、等待标志、禁用按钮、重绘。这一步仍在等权限回调。处理帧先在 `0x3a57a2` 递减计数，保存后在 `0x3a60ad` 一带以当前时间加三秒，随后启用按钮、清除计数，再取时间。时间**严格超过**期限才清消息。此处即使回放暂停，墙钟仍会走。

〔观测〕`0x3a616c` 清面板，`0x3a6172` 释放面板借用，`0x3a6188` 置刷新位，`0x3a618f` 清期限。`0x3a6aaf → 0x3dcbb0` 在没有客户端时提前返回，刷新位留给下次。客户端在场时由面板消费，按当时的历史模式取公式。把标志置位和重建文字分开，才能解释没有新提交时也会恢复旧式。

〔观测〕原版面板 `0x3ddd17 / 0x3ddd63` 均调用 `0x41ce80`。在本节未暂停且有客户端的路径上，第一次增加纹理引用时加载器借用为 1，读按钮图标和第二次增加引用时均为 0，随后减引用、写图标、再减引用。无客户端时没有这六次调用。探针在优化库执行实际复制代码，不依赖独立的 `clone` 符号。

〔观测〕普通和带视频的玩家库分别比对 21 组 122 步，PNG 保存入口 22 次，到期刷新 19 次。另以两端客户端和面板核对 8 组 48 帧，含暂时移去客户端再接回。`410e037b` 到期刷新 0 次，14 帧的面板文字有别。前一组替换了引擎和保存调用，后一组也拦截了标签操作。

〔观测〕另用 Godot 在同一暂停点实际保存 PNG，检查文件和提示前后的面板文字。All 恢复 `Pilot: dy/dx = x+3`，Recent 保持空白。开发、普通、视频三库与原版在这两种设置下都恢复，提示消失的采样区间都跨过三秒。旧玩家库的 All 未恢复，只检查 Recent 会漏掉问题。`replay_export_scene.py` 另在三个视口尺寸解码片段、摘要和截图，不以压缩字节或帧数相同为判据。

以下 `P` 为带 Unicorn 的 Python，`PLAYER` 是未剥符号的玩家库。`CLIENT`、`VIDEO_CLIENT` 是已导入资源且部署对应库的项目目录。实机场景在隔离回环和独立用户目录下运行。

```bash
"$P" re/tools/screenshot_lifetime.py --check --player "$PLAYER"
"$P" re/tools/hud_panel_lifetime.py --check --player "$PLAYER"
"$P" re/tools/screenshot_history_scene.py --check --client "$CLIENT"
"$P" re/tools/replay_export_scene.py --check --check-sizes --client "$VIDEO_CLIENT"
```

## 344. 根按钮读状态和归还借用的时机

〔观测〕Linux `0x3b0830` 的加机器人命令在 `0x3b2d43` 取得后端共享借用，`0x3b2d58` 查房主，弹窗返回后才在 `0x3b2d7c` 归还。272 组弹窗与房间操作覆盖找到、缺节点、无权和借用冲突等分支。旧库有 30 组在显示调用前就归还，最终可见性相同。

〔观测〕直接加入时，查找输入框期间持有根对象的可变基类访问，取文字前已释放。节点名或类型错误会走原版 `graphwar_root_node.rs:393:136` 的解包失败。5 组节点检查与 19 组房间命令分开跑。有效 IPv4、带作用域的 IPv6 都执行真实解析 `0x92eaf0`，释放解析缓冲 `0x528070`、销毁 GString，然后才在 `0x3b331f` 独占后端，交给连接入口 `0x5159a0`。连接、网络线程和 Godot 调用用替身记录。

〔观测〕LAN 和直接地址 Broker 分别在独占中检查和安装。已安装 LAN 时跳过本地地址查询。断线确认在 `0x3b338a` 归还借用后于 `0x3b338e` 读模式，退出设置在清理后于 `0x3b2fa1` 读模式。切屏前复制广告对象。用回调更换模式或把广告对象从 40 换为 50，前两种命令按更新后模式选屏，广告仍发给 40。切屏探针另测了 8 组替换。〔未知〕真实引擎回调能否恰在这些位置修改上述值。

```bash
for t in root_popup_commands root_join_ip_control join_commands screen_lifetime; do
  "$P" "re/tools/$t.py" --check --player "$PLAYER"
done
```

## 345. 公式记录与平局图标的取值顺序

〔观测〕Linux `0x3dd50c → 0x4565f0` 取得当前函数，`0x456747` 复制内容。面板取名字和颜色后，在 `0x3dd78e` 再复制用于追加的文本。历史分支在 `0x3dd979` 复制名字，`0x3ddacd` 复制修正后的函数，缺名可经 `0x3ddb70` 跳过。用实际客户端订阅和合成节点比较 18 帧及 5 组故障。`410e037b` 的调用和标志检查也通过，但复制次序在 11 帧不同。

〔观测〕平局图标在 `0x3d9181` 先检查 SkinIcon 的类型，`0x3d91b2` 一带复制空集贴图键，持有该字符串进入加载器借用。单槽隔离时记录到 23 字节分配，预占加载器可检查失败前最后一次类型调用。两端 18 次刷新各有 2,784 次调用和 1,597 次类型操作。旧库 6 组平局顺序不同。未定胜方的内部字节仍为原版 3、复原端 255，按未定状态比较。以上未测屏幕像素。

〔逐位〕四个旧结果值 × 八个阶段，在入队点截取后执行双方序列化。Linux `0x4780c0` 发布时仍见旧结果，`0x504500` 的 `GameStateInfo` 只编码阶段。32 对报文逐字节相等，共八种。探针从各自构造器读取未定值，战役和弹坑检查也沿用这点，防止给玩家库写入另一编译器的无效枚举字节。

〔观测〕以 `#[repr(u8)]` 的 0、1、2 三值枚举构造静态数组 `[Some(A), Some(B), Some(C), None]`，运行 `rustc --crate-type lib --emit=llvm-ir`。1.96.0 末字节为 `03`，1.99.1 和 1.101.0 为 `ff`。这能在不改 Rust 声明的情况下重现所见差异。原版声明的证据限度见 §118。

```bash
"$P" re/tools/panel_history.py --check --player "$PLAYER"
"$P" re/tools/victory_panel.py --check --player "$PLAYER"
```

## 346. 截止刻和面板读数

〔观测〕Linux `0x3dcd47`、`0x3dcd49` 与 `0x3dcf3b`、`0x3dcf41` 的剩余量计算在零饱和。有限时读数按剩余 tick 整除 60，所以剩 60 刻显示 `00:01`，剩 59 刻已经显示 `00:00`。即使有限截止值为零也优先于回合上限。无限时先看回合上限，有上限则显示剩余回合，没上限则写五个空格。同步与执行阶段忽略探针里的时钟回拨，终局阶段仍接受，见 `0x3e28c9` 至 `0x3e28e3`。

〔观测〕冻结录像 `1782642102` 取 16 个事件落点，另跑 28 步合成边界和无客户端保护。按事件逐次驱动，编号 420、422、423 同在 48324 刻，读数依次为 `00:39`、`00:59`、`00:59`。截止更新先于等待输入状态。编号 492 进入终局仍读到 `00:08`。两端实际反序列化并调用客户端回调，拦截面板文字、清空与管理器查询。消息能在同一帧合并处理，不保证这些中间读数都能被玩家看到。

```bash
"$P" re/tools/panel_clock.py --check --player "$PLAYER"
```

## 347. 回放按钮的清理与音频写入

〔观测〕Linux 前进、后退、暂停分别在 `0x3b0bdf`、`0x3b0b05`、`0x3b1535` 判回放模式。只有后退在取得后端独占前先清画板、归还画板守卫，再清面板、归还面板借用。即使没有可跳的检查点，画板存在且调用正常返回时，根命令仍会发一次重绘请求。两个跳转键均未直接改隐藏静音。暂停键在缺客户端或播放器时仍可向音频对象写入假，主总线取手动静音与隐藏静音的逻辑或。

〔观测〕根按钮与回放播放器共 321 组配对轨迹，另两组故意改坏的轨迹均拒绝。画板保留真实绑定和释放动作，清理本体、时钟、音频及引擎调用有替身。进入回放大厅另有 47 组原版样本。其中 17 组 `replay` 从双方根命令入口核对，9 组到切屏，4 组解包失败，绑定和借用失败各 2 组。28 组只在聊天或清理层比对，其他命令的 2 组前置失败只有原版。普通与视频两种根布局各比较 45 组。

```bash
"$P" re/tools/replay_command_scope.py --check --player "$PLAYER"
"$P" re/tools/replay_setup_nodes.py --check --player "$PLAYER"
```

## 348. 按钮处理和状态切换时的根字段

〔观测〕Linux 2.0.60 根节点在 `0x3a7cd3` 调用 `check_save_level`，返回到 `0x3a7cd8` 后重新读前态。进入准备页时，把保存期间的前态从 6 改成 5，后续只清画板。反向从 5 改成 6，后续先停客户端、停服务端、显示战役页，再清画板。这两次人为写入用来区分读值时机。原版在 `0x3a8a09` 写入新前态，405 个常规组合中写 360 次，前后相同时不写。

〔观测〕以 5 个应用模式、9 个前态和 9 个后态交叉对照，另测 45 个无画板的准备页组合、两次前态注入和两次模式注入。`9b463ff1` 普通玩家库在前 450 组中有 156 组调用或字段访问顺序不同，4 组注入也均有差异。当前普通版和视频版的调用与前态写入分别与原版全部吻合。根按钮另测 7 组字段访问，包括权限申请未成功时只进入等待。旧版连不涉及录制的命令也会整组回写。

实时路径直接操作 `GraphwarRootNode`，去掉整组复制和恢复。按钮、切屏及准备页的离线模型留在 `re/scaffold/`，由研究端测试显式引入。〔未知〕原版源文件如何声明局部变量，以及实际场景能否在上述调用中改写前态。观察到的机器码使用字段与 Rust 源码声明之间没有一一对应关系。

下文 `P` 为安装了探针依赖的 Python，`PLAYER`、`VIDEO` 分别为保留符号的 Linux x86-64 优化玩家库与视频玩家库。`OLD`、`OLD_VIDEO` 为同配置的 `9b463ff1` 负对照。以下按每个配置单独计数。

```bash
"$P" re/tools/root_button_fields.py --check --previous "$OLD" --previous "$OLD_VIDEO" --player "$PLAYER" --player "$VIDEO"
for lib in "$PLAYER" "$VIDEO"; do
  "$P" re/tools/root_transitions.py --check --trace --player "$lib"
done
```

## 349. 断开时何时保存、何时弹窗

〔观测〕Linux `0x3a703e..0x3a73ce` 在一次后端独占借用中处理客户端、服务端、局域网和目录服务。客户端存在时，`0x3a705b` 先读应用模式。值为 1 或 2 时保存，即使回放槽也有值。读出断开原因后，停止客户端并释放回放。退出这次借用后才查标签。

〔观测〕`0x3a7448` 通过 `0x3ab290` 从根节点的场景树查找标签，不依赖弹窗键存在。缺失会到 `0x3a91de` 的 `unwrap_failed`（原版 `739:152`）。成功时 `0x3a746f` 先归还基类借用，再于 `0x3a74b9` 或 `0x3a7508` 写入默认文本或具体原因，`0x3a7528` 再读模式决定是否显示弹窗。在标签回调中注入 2 → 4，出现保存但不弹窗，4 → 2 时相反。

〔观测〕每个配置 238 组，对拍调用顺序、借用状态、槽位快照、模式和文本。90 组缺标签只比到解包失败入口。旧版 233 组存在差异，当前两种配置均与原版吻合。引擎树和部分服务调用使用替身，未断言日常断网能触发缺标签或模式突变。

```bash
"$P" re/tools/disconnect_phase.py --check --previous "$OLD" --previous "$OLD_VIDEO" --player "$PLAYER" --player "$VIDEO"
```

## 350. 截图倒计数和回调重设

〔观测〕Linux `0x3a57a2` 在倒计数仍大于零时只写 4 字节计数。空闲时没有相关写入。提示到期清理期间，探针把倒计数重新设为 `Some(7)`。原版与当前两种玩家库均保留 7，旧版会在回调后再写回 1。测试使用合成字段，尚未观测到真实回调这样改值。

〔观测〕每个配置 9 组。旧版有 8 组写入或调用次序不同。当前写入、调用和结果均相同。**读取指令仍有差异**，两个配置各有 9 组读序列不同，包括读取判别值的宽度以及视频分支预读。`--exact-reads` 会报告失败，不能按逐条访存一致记账。

```bash
"$P" re/tools/screenshot_access.py --check --previous "$OLD" --previous "$OLD_VIDEO" --player "$PLAYER" --player "$VIDEO"
```

## 351. 录制开始前的三处失败边界

〔观测〕Linux `save_clip` 和 `save_summary` 在 `0x3b1a14` 和 `0x3b3af9` 找不到播放页就返回。此时摘要路径已经处理权限、设置倒计数 `Some(1)`。若播放页存在，取视口、纹理或图像返回空则分别到解包失败。对应原版源码行 573 和 537，各在列 60、83、104。本节初测时复原端共用取图函数，拆分后的行列与图像归还顺序见 §397–398。无显示驱动、未编入视频编码器时的提示属于复原端保护。

〔观测〕按键对照 24 组缺键场景和 9 个空值停止点。旧视频版全部 24 组与原版有差异。当前版在所测场景与停止点吻合，空值注入只跟踪到解包失败。没有据此认定真实窗口中会发生这些异常。

〔观测〕选择目标另测 9 组。`0x3b1c73..0x3b4346` 的片段路径独占后端，在 `0x3b432b` 先释放时钟。旧版 9 组都额外克隆一次后端 `Rc`。摘要在 `0x3b3d7b..0x3b40e4` 遇到空回放或空检查点时先丢写入器，面板存在才恢复按钮并清摘要标志。缺面板时 `Some(1)` 和摘要标志均保留，旧版有两组终态不同。当前版全部对齐。

```bash
"$P" re/tools/video_view_failures.py --check --previous "$OLD_VIDEO" --player "$VIDEO"
"$P" re/tools/video_target_order.py --check --previous "$OLD_VIDEO" --player "$VIDEO"
```

## 352. 一帧内的两次录制判断

〔观测〕Linux `0x3a61ae` 先检查倒计数与写入器，进入摘要处理时还要考虑等待状态。到 `0x3a65f1` 又检查摘要标志与写入器，因此可以在同一帧进入片段路径。合成前态为有写入器、摘要标志为假、倒计数 1、尚未到目标刻时，实际顺序为加帧、查下一个检查点、再加帧、注入一帧。另测等待期间到达目标刻，仍会留下 `Some(0)`。面板不存在时，视频保存不新设提示到期时间，截图仍会设。

〔观测〕19 组与原版配对，核对 44 个回调观察点及各阶段控制字段。时钟、图像、面板和写文件调用由探针控制。失败分支核对已发生的动作和结果类别。〔未知〕普通用户能否产生上述混合前态，以及驱动和文件系统返回的具体错误文本。

```bash
"$P" re/tools/media_frame_paths.py --check --player "$VIDEO"
```

## 353. 视频写入器构造与空画面

〔观测〕Linux `0x4f0c02..0x4f0c17` 把奇数尺寸向上补偶，`0x4f0cc0..0x4f0ccb` 以 32 位无符号值扩展。输入 `(i32::MAX, 0)` 对应 `(2147483648, 0)`，第二维为零，未申请超大画面。`0x4f0c36..0x4f0c4c` 的两种步长分别是 16,666,667 和 500,000,000 纳秒。这是视频时间戳步长，游戏时钟另计。

〔逐位〕19 组尺寸乘两种模式，逐项比较初始码流、补齐尺寸、YUV 缓冲、初始时间戳和步长。旧版在 22 个零面积样本提前返回 `Empty`。当前构造器直接返回写入器。另将编码器工厂结果注入为 `-1`，原版在 `0x4f0dca` 到解包失败（`61:37`），复原端同样停在解包，旧版返回错误。〔未知〕发行库的实际工厂能否触发该错误。空面积的构造和后续加帧分开验证。

〔逐位〕另以 11 组人工图像、空流和失败条件实跑编码与封装，对照两端返回的 H.264 和 MP4 字节，缺失输出也逐项检查。未用这些样本判断平台相册可见性。

```bash
"$P" re/tools/video_writer_constructor.py --check --previous "$OLD_VIDEO" --player "$VIDEO"
dump="$(mktemp -d)"
GW2_VIDEO_DUMP="$dump" cargo test --offline -p gw2-re --test graphwar_video_writer
"$P" re/tools/video_writer_oracle.py --check --compare "$dump"
```

## 354. 准备页从谁的请求算起

〔观测〕Linux `0x3dee00` 的四个分支分别在 `0x3dfd54`、`0x3df250`、`0x3df75e`、`0x3df547` 调 `0x3e5910`。服务端处理每条切换请求时才检查准备阶段和已登记玩家的最小连接号。同一批中，90 登记后立即发四项，89 随后登记也发四项，两组均获准。次序反过来只有 89 的四项获准。双方都已登记时，90 再发不会切换。连接号只用于这组受控时序。

〔逐位〕两种顺序各 9 刻、63 次判权。双方下行合计分别为 16,600 和 17,880 字节，原版与复原版逐字节相同。〔观测〕每种顺序另核 19 个客户端采样点。两人都可将请求入队。图标以收到的模式和刷新时刻为准。四项在同批各切 4、2、2、6 次时，每位接收端各收 14 次模式通知，末值回到刷新前，四个图标都没有变化。开局前后各发四项的对照，还包含重发当前值的同步消息，不能按下行条数统计成功按键。

```bash
"$P" re/tools/setup_options_pair.py --check --player "$PLAYER"
```

## 355. 同时回合的两只待机环

〔观测〕Linux 服务端切换 `0x476730`、开局 `0x46f690`，客户端 `0x518400` 和 `0x3e2830` 处理消息。绘制入口 `0x4b2890` 在 `0x4b2e15` 取得小数刻。使用四组服务端随机表初值，分别在客人加入前切换、两人加入后切换、切换和开局同批送达。即使等待通知先于模式重播，正常参战两端在首发前都保持两只环张开。首发后只新增射手的闭合起点。

〔逐位〕12 组配对，上行 144 帧共 5,568 字节，下行 2,600 帧共 168,004 字节。两端独立运行服务端和两名客户端，分别核对接收端字节。1,944 对绘制中首发前 1,080 对，共核对 11,664 段弧、5,832 个箭头的参数和绘制顺序。引擎调用和时钟有替身，不含像素或真实网络时延。

〔观测〕另测 10 组访客接入。第 6 刻接受连接，第 7 刻办理握手时游戏已开始，可能被拒。已知同时模式的稳定观众看见两个张开的环。尚未知模式的访客在移除消息迟到的窗口中可能只剩一人待发。若两环都可见，第一帧弧参数仍与对照相同，下一刻才看到其中一个开始合拢。把同一字节串合并投递时，客户端一次处理就已断开。40 刻延迟为实验输入。〔未知〕玩家实测场景有无同样的收包顺序。

〔逐位〕访客实验的服务端下行 2,341 帧共 148,167 字节。〔观测〕154 个服务端步骤、1,622 条事件以及 20 次绘制、99 段弧。客户端派发核对两库各自解码结果。未把第三方 JSON 解析器再编码后的浮点数当作原始字节。

```bash
"$P" re/tools/ring_room_opening.py --check --player "$PLAYER"
"$P" re/tools/ring_join_timing.py --check --player "$PLAYER"
```

## 356. 第九关最后两发能否合计清靶

〔观测〕Linux 第九关（内部索引 8），固定开局，前四发均为 `x/`。核对 `0x475a77`、`0x475d2d` 和 `0x475c14`。表内的靶子编号和刻数只指这组输入。第五回合结束时先更新次数，再向三靶重发存活，清掉死亡时刻，保留已挖地形。最后一发清掉全部目标时获胜。两组把三个目标分到两发打的样本都判负。

| 第五发命中与死亡刻 | 恢复刻 | 第六发命中与死亡刻 | 终局刻与结果 |
|---|---:|---|---|
| 93 在 649，94 在 679 | 771 | 95 在 893 | 1038 负 |
| 95 在 612 | 757 | 93 在 916，94 在 946 | 1038 负 |
| 93 在 649，94 在 679 | 771 | 95 在 893，93 在 927，94 在 956 | 1046 胜 |

〔逐位〕3 局 18 发，碰撞后点列与回合末地形分别对照。下行 600 帧共 38,693 字节一致。〔观测〕119 个步骤含 3 次开局检查，740 条事件解码一致。关卡入口直接调用，时钟、随机输入及传输受控。未测画面。

```bash
"$P" re/tools/campaign_last_targets.py --check --player "$PLAYER"
```

## 357. 调试场景的三种差异

〔观测〕双房测试第 2 例的第一房有一次严格对照失败。两端取号摘要均为 `80d14b0d…`，终值 460。在从零起的命令第 8 项，原版先收到 232 的非空更新和发射，再收到 229 的空更新。复原端先收到 229 的空更新。两端按玩家拆分的命令顺序相同，全体命令及下行通知分别计重后相同，通知首差在第 167 项。原版这次的命令摘要是 `016afbd8…`，复原端与旧基准均为 `6547452e…`。同一开发库重跑 4 房、每端 674 条规范化通知通过。〔未知〕哪一次调度引起跨玩家次序变化。保留全局顺序断言，与 §342 的取号差异分开。

〔观测〕哈希表测试的开发库两次提前退出，按已完成场次定位到 `p1_mid` 和 `p5_client_screens`。两次都缺终态和最终跟踪记录，Frida 只报告进程终止，没有崩溃对象。后一次看见引擎报告信号 11。原输出只留下未知模块地址，不能由低位相同判断责任模块。补充诊断后同一开发库连续跑完 7 场，另把这两个场景成对重跑 3 轮均通过。优化玩家库在 `--strict-main --all` 下跑完 11 场。诊断只解析受测子进程的阶段、信号和映射内位置，不能用成功标记掩盖已报告的信号。

〔观测〕另一处发生在斜线轨迹的音频跟踪，入口报 `unexpected pump`，退出时报 `current` 仍为 `undefined`。成功进入时它应是对象，正常离开后才会变成 `null`。〔推断〕可能在挂钩时错过了根帧入口。旧日志未记线程，不能排除别的调用来源。现记录出错阶段、帧与处理次数、线程及调用位置。〔逐位〕同一开发库复测水平与斜线轨迹，双方共有的 4,991 和 10,879 个双声道帧分别相同。样本长度按两端共有前缀计算，未检验真实扬声器输出。

在独立回环环境中，`DEBUG_CLIENT` 指向已导入资源并部署调试库的项目。三个命令仍独立判断成败。

```bash
"$P" re/tools/paired_turn_scene.py --check --client "$DEBUG_CLIENT"
"$P" re/tools/hashmap_order_scene.py --check --client "$DEBUG_CLIENT"
"$P" re/tools/audio_frame_scene.py --check --client "$DEBUG_CLIENT"
```

## 358. 玩家已经移除，机器人还要不要算

〔观测〕Linux `0x47a520` 收到玩家 7 的移除事件，`0x47a5a9` 进入记录析构，`0x48084a` 经 `0x9bab48` 到 `0x90c7f0` 分离线程，`0x48087a` 再关闭接收端。此时再启动先前取得的工作闭包，`0x438780 → 0x47a300` 仍进入普通 `0x51b440` 或微分 `0x51d080` 搜索。`0x47a448..0x47a4b0` 释放发送失败退回的结果，随后向管理器送 Tick，没有公式更新或发射请求。

固定棋盘、随机输入和每次读钟为零。向机器人管理器单独投递士兵 101 的移除作为对照，此时玩家 7 的接收端仍开着，可以收件并提交更新和发射。表中是一份工作闭包的结果，末列为发送时向量的元素数，发送仍会失败。

| 代数 | 模式 | 评分次数 | 耗用的 u32 | 发送项数 |
|---:|---|---:|---:|---:|
| 1 | 普通 | 53 | 794 | 10 |
| 1 | 微分 | 11 | 190 | 1 |
| 3 | 普通 | 159 | 1,832 | 10 |
| 3 | 微分 | 33 | 601 | 1 |

〔观测〕`4316a915` 的线程登记表未启动时已经与上表相符，进入正常运行状态后，退役句柄会让相应线程第二次读钟得到 `Duration::MAX`。两模式都不再评分，普通送出空向量，微分送出一项。当前版本只在卸载阶段设置这一截止条件。普通与视频玩家库各跑 24 组，含原版控制、登记前、运行中和卸载中，运行时与原版的评分记录、耗字、结果及释放检查均通过。旧库另按原先会取消的行为反向检查。

〔观测〕之前的待收件探针有一个失效分支。拒收时直接把发送器描述对象当作函数地址传入模拟器。现与成功分支共用真实发送入口，分别检查 `Sender::send` 和内联的无界通道返回布局，拒收时还要验证向量原样归还及内容未改。两个玩家版本各重跑 8 组，涵盖先发送与先变更两种次序。

〔未知〕实验拦住实际线程创建，提供合成句柄。卸载对照在 `shutdown` 进入 `join` 时暂停，再执行工作闭包，未在主机卸载仍有线程的动态库。复原端保留句柄并在关闭时等待线程退出，与原版分离句柄仍有差异。现有证据不能认定原版也会发生复原端曾遇到的卸载崩溃。运行途中移除的读钟行为另有 Rust 回归，尚缺原版在同一代中间被移除的直接对照。

```bash
# PLAYER 和 OLD 指同配置的新旧 Linux 优化玩家库，旧版用 4316a915。
for n in 1 3; do
  "$P" re/tools/bot_worker_retire.py --check --previous "$OLD" --level "$n"
  "$P" re/tools/bot_worker_retire.py --check --player "$PLAYER" --level "$n"
done
"$P" re/tools/bot_result_pending.py --check --player "$PLAYER"
"$P" re/tools/bot_worker_entropy.py --check --player "$PLAYER"
"$P" re/tools/bot_exit_receiver.py --check --player "$PLAYER"
```

## 359. 两台处理器的 x87 舍入

〔观测〕沿用 §137 的 Windows 2.0.60 DLL，SHA-256 `ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8`。在 Ryzen 9 7945HX 的 Wine 11.23 和 Core i5-1340P 的 Wine 11.23 Staging 上，各用同一份 `probe_slice.exe` 调用原版 7 个标量入口。各机指定逻辑 CPU 0、8 各跑一次，机内两份 `--all-diffs` 日志逐字节相同。原版输出按位与 30,106 条历史记录比较，下表两列为原版相对历史的差异数，末列直接比较两台原版的输出。

| x87 控制字 | AMD | Intel | 两机原版逐位相同 |
|---|---:|---:|---:|
| `027f` | 139 | 138 | 30,105 / 30,106 |
| `037f` | 4,991 | 4,990 | 30,102 / 30,106 |

〔逐位〕以下为两机的全部差异。行号从文件首行算起，含表头。两台的 `tan`、`log10` 在 `027f` 下各有 72、66 条偏离历史，逐行对上。`037f` 的 `pow` 各有 1,948 条偏离历史，其中三条在两台机器上又相差一个双精度间隔。只核计数会漏掉这三条。

| 控制字 | 原表行 | 运算 | AMD | Intel | 历史 `027f` |
|---|---:|---|---|---|---|
| 两档 | 17729 | `ln` | `3fbb31158e24bad4` | `3fbb31158e24bad3` | `3fbb31158e24bad3` |
| `037f` | 27992 | `pow` | `484788fbaa74d8aa` | `484788fbaa74d8a9` | `484788fbaa74d86b` |
| `037f` | 28523 | `pow` | `4fc371b9c378e56b` | `4fc371b9c378e56a` | `4fc371b9c378e55e` |
| `037f` | 28677 | `pow` | `35d3d8d7f46c86a1` | `35d3d8d7f46c86a2` | `35d3d8d7f46c86b5` |

〔逐位〕原版 `0x1378a80` 在输入 `3ff1cb0395302059` 上走 `FYL2XP1`。直接读出的 80 位值在 AMD 为 `3ffbd988ac7125d69c00`，恰在中点，在 Intel 为 `3ffbd988ac7125d69bff`，低一个扩展精度单位。两台两档都与各自的 Linux 原生指令探针一致。AMD 的 Windows 11 客体也得到前者。〔未知〕未取得历史采集机的中间值。此处证明两种舍入结果都可复现，不据此判定历史机型。

〔观测〕原版 `pow` 的普通有限数路径在 `0x1375d12..0x1375d33` 调用 `log2l`、乘指数、调用 `exp2l`，两函数为 `0x1378bb0`、`0x1378a00`。三组底数均走 `FYL2X`。原生探针中，AMD 对应的 80 位对数尾部分别是 `6cc3/4d03/2d6f`，Intel 是 `6cc2/4d02/2d6e`。两档的对数均差一格，`027f` 下乘法舍入后相同，`037f` 下从乘积到最后存回仍有差异。〔逐位〕原生探针最终输出全部对上本机 DLL。〔推断〕中间差异来自上述指令，未逐指令截取 DLL 内三个幂运算的中间值。

同一份 Linux x86-64 基础指令集 ELF 在 AMD 32 个和 Intel 16 个逻辑 CPU 上运行。Intel 的 CPUID `1aH` 核心类型 `40h` 与 `20h` 各 8 个逻辑 CPU，机内输出完全相同。另在每台分别用 GCC、Clang 重编，三份程序输出在各机内逐字节一致。`ln` 每个逻辑 CPU 每档重复 256 次，另测 1 和 2 的分支。Linux 探针不加载 DLL。只执行 `windows_runtime_probe.py --check` 只能检查历史舍入区间。

```bash
# 每台机器各留一份 CPU 日志。保留同一可执行文件作跨机对照。
cc -std=c11 -O2 -Wall -Wextra -Werror re/tools/x87_log_cpu.c -lm -o "$OUT/cpu"
"$OUT/cpu" >"$OUT/cpu.log"
# 从含 .reference/windows 的目录执行 §360 的产物。只重定向标准输出。
wine "$OUT/probe_slice.exe" --all-diffs >"$OUT/math.log"
# 收齐两机日志后，以相同顺序传入。去掉 --cpu 可单独核对 DLL。
"$P" re/tools/compare_windows_math.py "$AMD/math.log" "$INTEL/math.log" \
  --cpu "$AMD/cpu.log" "$INTEL/cpu.log"
```

## 360. Windows 玩家库的数学调用

〔观测〕原版 `place_entity` 的 `0xd67e1` 和 `EffectData::new` 的 `0xc75b1/0xc774a/0xc793e/0xc7ade/0xc7c31` 直接调 `0x13753d0`。Rust 1.99.1、llvm-mingw 20240917 UCRT 下，角度循环直接写 `f64::sin_cos` 时，玩家 DLL 两处函数各有 1、3 个直接调用点，均无内联三角指令。〔逐位〕与原版 `0x13753e0` 起的 39 字节核心相同。旧库两函数各有 1、2 处内联路径，新的调用检查会拒绝。独立调用点数和函数栈帧仍不同。

〔逐位〕Windows 11 x64 客体和 §359 两台 Wine，各用 `-Copt-level=0` 和 `3` 在 `027f`、`037f` 下比较原版与 Rust。每组的 4,384 对正弦和余弦均一致，包括 16 个放置角、240 个爆炸角、边界、大数和特殊值。故删除角度循环的手写 x87 包装。该结论不外推到单独的 `sin` 或 `cos`。

另对 7 个标量分别构建独立 EXE 和完整无视频玩家 DLL。EXE 做 21 个 COFF 转跳检查并逐项核对 IAT，DLL 直接运行复原端 `evaluate_recursive`，对照原版 `0x2cbd0` 和 `0x2f4f0`，核对参数、游标、控制字和输出 64 位。下表为 AMD 上完整 DLL 的逐位差异数，每格分母 30,106。四个实验库只在独立源码副本中将计算改为 Rust 常规调用。均以同一进程、同一控制字下的原版为对照。

| 链接配置 | Win11 `027f` | Win11 `037f` | Wine `027f` | Wine `037f` |
|---|---:|---:|---:|---:|
| 当前适配 | 0 | 0 | 0 | 0 |
| 默认 UCRT | 7,633 | 5,243 | 7,550 | 5,156 |
| `-lmsvcrt-os -lmingwex` | 0 | 0 | 0 | 0 |
| 只引入所需对象和两个导入 | 0 | 0 | 0 | 0 |
| Rust 1.99.0 便携包的 MinGW 库配 rust-lld | 0 | 0 | 0 | 0 |

〔观测〕部分链接取 `libmsvcrt-os.a` 的 `sin/cos/exp/log/pow`、`libmingwex.a` 的 `ldexp`，仅从 MSVCRT 导入 `tan/log10`。全库链接的实验 DLL 另带非数学导入。便携库实验仅替换链接输入，仍用 Linux 上的 Rust 1.99.1 交叉编译。〔未知〕未证明与发行版工具链、全部 CRT 副作用和 Windows MSVC 构建等价。现有默认构建需兼容 UCRT，保留七个标量适配。程序不主动修改玩家的浮点控制字。

```bash
# Linux。PATH 放入 llvm-mingw bin。OUT 取新目录，RUST_MINGW 为已校验的便携包 tar.xz。
"$P" re/tools/windows_math_link.py --out "$OUT" --players "$RUST_MINGW"
"$P" re/tools/windows_math_link.py --out "$OUT" --players "$RUST_MINGW" --check
for opt in 0 3; do
  CARGO_MANIFEST_DIR=. rustc --edition 2021 --cfg test --target x86_64-pc-windows-gnu \
    -Clinker=x86_64-w64-mingw32-gcc -Copt-level="$opt" -Ccodegen-units=1 \
    re/tools/windows_sincos_probe.rs -o "$OUT/sincos-O$opt.exe"
done
"$P" re/tools/check_windows_sincos.py --player "$OUT/current.dll" \
  --probe "$OUT/sincos-O0.exe" --probe "$OUT/sincos-O3.exe"
rustc --edition 2021 --crate-type cdylib -O --target x86_64-pc-windows-gnu \
  -Clinker=x86_64-w64-mingw32-gcc re/tests/support/windows_x87.rs -o "$OUT/windows_x87.dll"
```

Windows 端从可信目录运行。`.reference/windows/` 中须有 `graphwarrust-2.0.60.dll` 和配套的三个运行库。逐一执行 `sincos-O0.exe`、`sincos-O3.exe`、`probe_{slice,os_ex,ucrt}.exe`。再以 `python -BI re/tools/windows_player_math.py --check --player 路径 --x87 路径` 分别测 `current.dll` 和 `plain-{slice,os_ex,portable,ucrt}.dll`。仅 `plain-ucrt.dll` 传 `--negative`。负对照要求两档都能检出差异。`--inspect` 只检查标记和已核的函数入口，编译器引起布局变化时须重新核对。

## 361. Linux 数学库的链接与装载

〔观测〕原版 `.comment` 记录 Rust 1.96.0 `ac68faa20`、Clang 21.1.0、LLD 21.1.0。以 `4316a915` 的玩家归档、同版 Rust、同一 Cargo.lock，在临时副本切换到 `ln/exp/powf` 常规调用。只改链接环境即可改变 ELF 对数学函数的符号版本要求。

| 编译条件 | 动态 libm 导入 | GLIBC 最高要求 |
|---|---|---|
| 原版 | 10 个均为 `2.2.5` | `2.17` |
| 宿主普通版 | 9 个，`log/exp/pow` 为 `2.29`、`expf` 为 `2.27` | `2.34` |
| Zig 0.13.0，目标 glibc 2.17 | 9 个均为 `2.2.5` | `2.17` |
| 同目标加视频 | 10 个均为 `2.2.5`，多 `logf` | `2.17` |

〔观测〕两份 2.17 产物的 `DT_NEEDED` 集合与原版相同，顺序不同。Zig 的 Clang 与 LLD 是 18.1.6，检查不涵盖本地 `fmodf` 实现。无法据此认定原版使用 Zig 或完整复现编译环境。

〔逐位〕沿用 Windows 表的 30,106 个输入，直接调用 Linux 原版和玩家库的递归求值器。以宿主 glibc 2.44 和 Steam sniper 2.31 的不同 libm 分别作为运行时，两个 2.17 构建各自都对上同库的原版全部返回位。宿主普通链接的负对照在两套运行时各差 1,432 个 `ln`，全部为原版 `7ff8000000000000`、实验版 `fff8000000000000`。原版本身换库则有 10 条返回位变化，`tan` 4 条，`cos/exp/pow` 各 2 条。保留普通宿主构建的版本选择，当前对照不能保证任意系统上的相同结果。

```bash
# GW2_RUST_BIN 指向 1.96.0 的 bin，ZIG 为 0.13.0 可执行路径，ABI 是新目录。
"$P" re/tools/linux_abi_repro.py --build "$ABI"
"$P" re/tools/linux_abi_repro.py --check "$ABI"
for kind in plain-glibc217 full-glibc217; do
  "$P" re/tools/linux_math_probe.py --check --candidate "$ABI/$kind.so" --libm231 "$LIBM231"
done
# 将 kind 另换为 plain-native 应因差异返回 1。省略 --libm231 只测宿主。
```

## 362. 档案字符串和文件的生存期

〔观测〕沿用 [§102](#102-根节点与玩家档案初始化) 的输入。[Linux 探针](../tools/player_config_lifetime.py)在原版 `new 0x416350` 和 `save 0x417560` 以及优化玩家库中执行机器码，替代文件、环境、字符串转换和分配器接口。只取[真值表](../fixtures/player_config_truth.jsonl)首步的 28 个构造和 10 个保存，检查输入唯一性、保存入口的接收者状态、开关文件、文本及最终状态。另加 6 个定向输入和 56 个长度、分隔符边界。

- 〔观测〕读取每个有第二段的行都会为去掉首尾空白的值生成字符串。命中名字或外观时再复制，完整例四次字段复制加三次当前外观到保存外观的复制。存在 `USERNAME` 但其值为空时不再试 `USER`。跟踪到的 12 次环境取值中有 10 次非空，释放环境返回值时已能读到新名字。
- 〔观测〕保存 `pink` 的指定样本逐段增长，容量依次为 8、23、46、92 字节。写入返回假仍关闭。读写成功打开后先关闭文件，再释放整段文本，最后放掉文件引用，是否销毁取决于引用计数。打开失败没有写入或关闭。
- 〔逐位〕本轮 Linux 普通和视频两库的 44 组、另 56 组采样记录各自与原版相同。只比较记录的文本、字段、容量和事件序列。早期两库的 44 组文件调用及最终状态已经相同，但其中 32 组完整记录有差异。仅改分配和释放顺序的中间库仍会先释放环境返回值再赋名。
- 〔观测〕[Mac 探针](../tools/macos_profile_check.py)另执行 2.0.60 的 `new / load / save`。x86_64 为 `0x4da10 / 0x4dd60 / 0x4eae0`，arm64 为 `0xf0734 / 0xf0a14 / 0xf1594`。每端 28、7、10 条首步的状态和写入文本与 Linux 表相同。另跑 7 个例子各两种文件引用设置，每组一次构造和三种保存分支。这里模拟了原版指令，未在 macOS 上启动引擎。

```bash
# P 指向安装了分析依赖的 Python，L 和 V 是带符号的普通及带视频优化玩家库。
"$P" re/tools/player_config_lifetime.py --check --player "$L" --player "$V" --trace
"$P" re/tools/macos_profile_check.py --check --trace
```

## 363. 外观按钮的借用和点击顺序

〔观测〕在 [§61](#61-玩家页商品网格) 的 Linux 建表路径上，[回调顺序探针](../tools/grid_callback_order.py)记录 `0x4f57d0` 中 15 个皮肤、15 张脸和 27 顶帽子的操作。先放图标，第一次可变借用写文字并释放，然后复制弱引用。第二次可变借用内分配 8 字节回调并追加，释放后再插入按钮。三处回调分配调用点为 `0x4f5c24 / 0x4f6295 / 0x4f6959`。旧实现提前生成弱引用和回调。普通及视频玩家库现均对上 57 个按钮的次序。另复查 [§294](#294-四种节点查询与玩家页缺失分支) 的 26 组错名、错类型及 [§326](#326-玩家页商品查找和档案写入) 的五处缺项。

〔观测〕[返回路径探针](../tools/player_grid_signatures.py)在 Linux 建表的 57 次插入、两次列表上色、一次整体刷新和一次加载返回时改写 `RAX / RDX`，两轮的 551 个记录和夹具结果相同。另核对 Android 及 Mac 两种架构的静态调用点。〔推断〕这些调用方没有消费原先用于测试的报告。现在将行号、次数等观测放在研究区，不能仅凭寄存器实验断定原源码的全部类型签名。

〔观测〕点击 `pink` 时换成不存在的皮肤名，原版 `0x4f7940` 仍先保存、取根并进入刷新，随后因缺纹理跳过两个列表。用有效皮肤配空行时两个列表都查，最终同样没有写图标。正常为 42 次。缺根时两种皮肤名均在保存后停在原版 `120:118`，单独换脸或帽子不用根。缺项由探针人工注入。

〔观测〕[实际场景](../tools/player_profile_order_scene.py)使用隔离用户目录和已导入的工程，跟踪 Linux 原版和两种玩家库的控制器、档案、贴图加载器借用及节点查询。根在建表时持有加载器借用，点选皮肤则在保存后才取节点。两种库各有 15 次操作，10 次写入、4 次打开失败、1 次锁定预览未写入。回调、档案内容、图标数和抽样借用状态一致。旧库可复现两处先后差异。未测系统权限、并发改档或移动端购买。控件转换与数组释放另见[§374](#374-外观控件的类型和子节点数组)。

```bash
"$P" re/tools/player_grid_signatures.py --check
for lib in "$L" "$V"; do
  "$P" re/tools/grid_callback_order.py --check --player "$lib"
  # 本节样本有独立调用。若 load_items 已内联，按 §400 改用 --player-abi inline。
  "$P" re/tools/grid_item_lookups.py --check --player "$lib" --player-host shared --player-abi unit
  "$P" re/tools/player_node_misses.py --check --player "$lib"
done
# C 是相应玩家库所在的完整客户端工程。每个版本各跑一次。
"$P" re/tools/player_profile_order_scene.py --check --client "$C"
```

## 364. 节点查询的七个历史排除项

〔观测〕C-20 关闭，沿用冻结分母。Linux 的 11 个按名入口由同一个 `GraphwarNodes::get_node_by_name<T>` 承担。[§294](#294-四种节点查询与玩家页缺失分支) 的四项已经在 F1，共 51 处调用。下面七项共 29 处调用。T82 只对当时的 F3 作排除，T172 原样继承这七行。它们恰好占据 527 行中全部的弱排除。另四行原先已在 F1，未走这道分类。

| 查询类型 | Linux 入口 | 递归入口 | 调用处 |
|---|---|---|---:|
| `GraphwarButton` | `0x3aaea0` | `0x3ad570` | 9 |
| `Label` | `0x3ab290` | `0x3ac770` | 4 |
| `Button` | `0x3ab390` | `0x3af0a0` | 7 |
| `LineEdit` | `0x3ab490` | `0x3ac3e0` | 5 |
| `GraphwarLanVBox` | `0x3ab690` | `0x3ace90` | 1 |
| `RichTextLabel` | `0x3ab790` | `0x3ac050` | 2 |
| `HBoxContainer` | `0x3ab890` | `0x3adc50` | 1 |

〔逐位〕以上七段长 `0xf9`。后六段各与首段相差 26 字节。〔观测〕[历史记录](../fixtures/f3_triage.tsv)把 13 处位移统称为类型槽，按指令拆开应为 9 处 RIP 相对寻址和 4 次直接调用。11 个入口中，前者和前三次直调的目标均相同，末次调用才指向各自的递归体。缺根窗口的位置都在原版 `src/graphwar_nodes.rs:8:62`。

〔观测〕[静态复核](../tools/node_query_units.py)先核对 Linux 的 `0x9bac98` 阳性槽和完整的 37 个调用者，再按调用者、查询类型与次数比对 Android 和 Mac 双架构，四份原版各有 80 个调用点。其中六处在对局屏和音频的循环引用构造器中。Android 的 11 个同名符号合为一个 `denom:in` 组。三个启动时的内联候选和 Windows 按子节点查找的实例另计。按[现行口径](00-status.md#21-函数级进度)，A 为 426/527，B 为 426/426，B′ 为 426/433。四项已共用一个落点，增列这七个类型不会增加 R6 的 310 个文件行号。

〔逐位〕[调用点配对](../tools/node_query_extra.py)从各自机器码读出 28 处固定名，保留两处同名的 `PlayerNameLineEdit`。另一处在原版 `0x4189df`，三份 Linux 库分别运行 `show_hide_campaign_levels(0)`，取到有序的 `level_0` 至 `level_20`。生成名字时截取查询参数，随后执行真实查询。每份玩家库与原版独立比较 49 组调用点和名字，每组八种合成树输入，共 392 例。命中核对引擎类 24 字节或项目类 32 字节，未命中核对 8 字节标签，另检查剩余输出区未改写。缺树、缺根各核对失败消息和相应源码位置。

〔观测〕常规玩家库有七个独立包装器。本次视频库把 `PlayerListContainer` 查询内联进 `GraphwarSetupControl::process`，从接收者类型检查前执行到递归返回，核对实际名字和输出缓冲区。两种配置另跑 §294 的四个类型，覆盖原版全部 51 条路径。本次向外展开为 55 和 59 条，差额来自遮罩与相册桥的调用路径。〔未知〕外层回调没有全部执行，静态调用处数不能推算每帧的查询次数。其中相册桥的单独对照及新计数见[§367](#367-相册节点的查找范围)。

```bash
P=.reference/venv/bin/python
# GD 为开发库，L、V 分别为保留符号的 Linux 普通、视频玩家库。
"$P" -B re/tools/node_query_units.py --check --library "$GD"
for lib in "$L" "$V"; do
  "$P" -B re/tools/node_query_pair.py --check --cross --player "$lib"
done
"$P" -B re/tools/node_query_extra.py --check --player "$L" --player "$V"
```

## 365. 开局时玩家缺少队伍

〔观测〕[缺队伍对照](../tools/turn_missing_team.py)在固定时钟、熵和内存连接下执行两端 Linux x86_64 房间代码。直调组在订阅注册完成后将取号器设为 1，建两人，跳过开局门槛。请求组正常接入两名玩家，每人两兵，发 `GameStartRequest`。两组各跑一次完整表，再直接调用 `remove_from_team`（原版 `0x3c1980`）仅删第一人的分队。请求组仍保留该玩家及其两名士兵和士兵的分队。下表只列持回合锁时的 `get_team` 参数和出场表。

| 入口 | 完整分队 | 人工删队后的查询前缀 | 仍在出场表中 |
|---|---|---|---|
| `0x46f690` | 查 2、1、2，得到 `[2,1]` | 2、1、2，随后反复查 1 | `[2]` |
| 房主的正常开局请求 | 查 94、91、94，得到 `[91,94]` | 94、91、94，随后反复查 91 | `[94]` |

〔观测〕原版 `0x46fbc0` 与 `0x46fce4` 两次扫描均可见无队伍返回值 2。第二遍耗尽后 `0x46fc92 → 0x46fb20` 重新读取长度，`0x46fb27` 只在长度为零时退出。`0x46fb2d` 连续四次只剩未分队者。`7ee15f36` 所用旧逻辑在第 5 次查询后继续推进，请求组甚至发出 `TurnInfo(94,96)`。移除 `initialize_players_turns` 内额外的无进展退出后，普通和视频玩家库均与原版一样，到了第 11 次查询还持有回合锁。探针在此截停，检查未消费队列和已发报文。只在有界模拟中制造缺口，不将停滞输入交给真实进程。

〔观测〕普通房 `0x3dfc30` 与投票 `0x473e22` 均到 `0x474490`，经 `0x474881` 进入开局。另有 21 处战役直调。[静态路径检查](../tools/turn_team_paths.py)先核对 `0x9bac98` 的阳性调用。原版 Linux、Android、Windows 与 macOS 两个架构的开局调用计数都为 1 加 21。以下控制流检查仅限 Linux。`request_new_player` 在 `0x473a67` 登记玩家，`0x473a9e` 入队，`0x473b0c` 设队。插入玩家后到正常返回 `0x473bba` 的路径均经设队。21 关在开局前都有第一队赋值，其中 8 关还会新增玩家并赋第二队。当前事件的订阅遍历结束后才会分派下一条事件。〔推断〕在两表原先一致、订阅存活、调用正常返回的前提下，新增玩家和移除回调内部的短暂缺队没有在已查路径上延续到开局。这里没有穷尽间接分派、异常退出或多局交错。

另测双方都投 `-skip`、一方投完紧跟退出、先前投过者退出、未投者退出。后两类分别用退出帧和 EOF。每种从建房开始重跑两次，哈希键为 `(4,78901)` 和 `(77,78901)`，末轮分别先读 90 和 89。〔观测〕共 12 间房、64 Tick，含首次开局 12 次。末轮重开 5 次，另 5 次到 `0x474797` 时仍待移除 94，2 次没有集齐投票。后 7 次都没进洗牌。入队时看见短暂缺队的有 `PlayerInfo` 24 次、`RemoveTeam` 10 次和 `EntityRemoved` 10 次。1,802 次出队、22 次开局检查及 17 次洗牌均未见缺队。〔逐位〕按连接、Tick 核对每端 197,439 个写出字节均一致。本组与[§220](#220-名单变化与开局请求的先后)的 30 间房分开计。〔未知〕尚无正常联机会触发上述重复查询的证据。

## 366. 出场轮转与同时行动的顺序

〔观测〕[三人开局对照](../tools/turn_opening_order.py)在第 4 个 Tick 让连接 89 为玩家 94 增兵，再申请一名玩家，最后开局。交换前两条请求会同时改变取号、分队时的实体计数和取键顺序。固定熵并不能保证出场表相同。为分开两种顺序的来源，另从同一个增兵在先的输入出发，每次只改一位。

| 输入 | 旋转后的出场表 | 顺序模式第一对玩家和士兵 | 同时行动的 `TurnInfo` 顺序 |
|---|---|---|---|
| 增兵在先 | 94、91、98 | 91 / 93 | 91 / 93，94 / 95，98 / 100 |
| 加人在先 | 94、91、97 | 91 / 93 | 97 / 98，91 / 93，94 / 95 |
| 仅翻转旋转随机字第 63 位 | 91、98、94 | 98 / 100 | 91 / 93，94 / 95，98 / 100 |
| 仅将空回合表第一把键由 159 改为 157 | 94、91、98 | 91 / 93 | 94 / 95，98 / 100，91 / 93 |

〔观测〕在洗牌前读到玩家表键 `(127,78901)`、士兵表键 `(130,78901)`。回合表单独换键时尚无条目，第二把键仍是 78901。洗牌用掉两字后才在首次持锁查队时翻转旋转字，两项人工干预分房运行。普通库查 `SliceRandom::shuffle` 入口。视频库将其内联，按 `initialize_players_turns` 中实际收集玩家键的调用点取返回向量，再在第一次 `thread_rng` 返回时读取缓冲。三个收集函数可共用机器码，不能只按被调地址下断。

〔逐位〕逐连接比较开局输出。改旋转字只改变顺序模式第 49 帧的 `TurnInfo`，改回合表键只重排同时模式第 50 至 52 帧。两种模式各四间房，每端 32 Tick、1,116 个出队事件、2,104 次发送，129,256 个写出字节逐一相同。计数包含两种人工干预。〔未知〕没有从编号预测随机键，也没有复现未控制的真实连接调度。

两节均使用保留符号的正式 Linux 玩家库。`--guarded` 只用于复查仍有无进展分支的旧库。新旧库互换预期均应失败。完整分队的 Rust 测试另外检查内层给定的随机字不替换外层房间随机流。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/turn_team_paths.py --check --cross
for lib in "$L" "$V"; do
  timeout 250 "$P" -B re/tools/turn_missing_team.py --check --player "$lib"
  timeout 250 "$P" -B re/tools/turn_opening_order.py --check --player "$lib"
done
```

## 367. 相册节点的查找范围

〔观测〕[§94 的六个分支](#94-相册调用和根节点析构)都从当前 `GraphwarRootNode` 的基类节点直接调用 `get_node_by_name_rec::<Control>`。从根窗口重新找会把更早的同名兄弟当成目标。系统名稳定时，iOS 或 Android 每次发布只查一个节点。六处是三条保存路径各有两种平台判断。

| 2.0.60 入口 | `process` | 递归查询 | 未走的窗口包装器 |
|---|---|---|---|
| Linux x86_64 | `0x3a5760` | `0x3acb00` | `0x3ab190` |
| Android arm64 | `0x39c8a0` | `0x3a51a8` | `0x3a21dc` |
| macOS x86_64 | `0x12d510` | `0x114860` | `0x111720` |
| macOS arm64 | `0x16e944` | `0x1576d8` | `0x1549a8` |

〔观测〕[原版调用者](../tools/album_oracle.py)沿用 24 组输入。Linux 执行到 `base_mut`、两次克隆、向上转换及 `0x47fb90` 释放，替换引擎绑定、类型判定和递归入口。合成绑定的两个计数在查询时为 `(1,1)`，在 `0x39fe10` 递延调用前为 `(0,0)`。查找失败也恢复计数。改成窗口句柄或阻止释放都会使核验失败。Android 和 macOS 只静态检查调用目标、名称和析构次序。

〔逐位〕[接收者对照](../tools/album_lookup.py)在 Linux 原版从六个调用处分别执行递归。普通和视频玩家库从共享的 `call_album_holder` 运行到释放返回。引擎提供子列表、名字和类型判定。在同一棵合成树上，按名字比较命中时的 24 字节、未命中时的 8 字节标签，并核对遍历和释放顺序。窗口 1 依次挂兄弟 2 和游戏根 6，根下有 3，3 下有 4。表中列出能转为 Control 的同名候选。

| 输入 | 原版和本次玩家库 | `da1642ea` 玩家库 |
|---|---|---|
| 2 和 3 都符合 | 3 | 2 |
| 只有 2 符合 | 无 | 2 |
| 只有根 6 符合 | 无 | 6 |
| 只有孙节点 4 符合 | 4 | 4 |
| 3 符合，模拟脱离场景树 | 3 | 取树失败 |
| 3 符合，模拟没有根窗口 | 3 | 取窗口失败 |

〔观测〕本次两种优化库各有 35 处窗口调用、3 处尾跳，按[§294](#294-四种节点查询与玩家页缺失分支)的四个类型展开为 53 条，覆盖原版 51 条。另两条仍是玩家页构造时的 `SkinBlock` 和 `PendingBlock`。相册改为直接递归后单独追踪，不再作为额外的窗口调用放行。普通版只编入截图，视频版还编入片段和摘要。前者静态追到两个名称，后者每个名称各有三条路径。两版共用的查找代码在每版里都只有一处。

〔观测〕[桌面窗口对照](../tools/album_scene.py)只替换媒体宿主读到的系统名，在加载主场景前挂同名兄弟。修正前的两次运行各有 15 项断言失败，截图、片段和摘要三次都发给了兄弟。改后模拟 Android 和 iOS 各通过 54 项，真实视图脚本依次向测试单例交付一张图片和两段视频。PNG 为 640×480，`ffprobe` 在每组的两个 H.264 文件中分别解码 5 帧和 90 帧。〔未知〕真实插件权限、系统相册可见性、同名兄弟在发行场景中的出现条件。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/album_oracle.py --check
"$P" -B re/tools/album_lookup.py --check --cross --player "$L" --player "$V"
# L 和 V 为本次普通与视频库，旧版复现使用 da1642ea 的两份保留符号库。
"$P" -B re/tools/album_lookup.py --check --legacy-window --player "$OLD_L" --player "$OLD_V"
python3 -B re/tools/album_scene.py
```

## 368. 音频路径与采样闭包

〔观测〕[构造器入口](../tools/audio_resource_paths.py)执行 2.0.60 的五种机器码，到资源加载函数入口截取地址、长度和实际字节，替代 Godot 返回值。每种都先传 `res://sounds/` 下的 `explosion.mp3`、`squash.mp3`、`spark.mp3`、`pop.mp3`、`unpop.mp3`，再读 `humm.wav`。没有去掉路径前缀。Linux PCK 的 692 项与发布清单一致，前五项有 `.mp3.import` 和五份不同的 `.mp3str`，WAV 有 260,380 字节且无导入存根。

| 原库 | `GraphwarAudioControl::new` | 首次 `load` 调用 → 入口 | `get_file_as_bytes` 调用 → 入口 |
|---|---|---|---|
| Linux | `0x4bf550` | `0x4bf58b → 0x4b1da0` | `0x4bf681 → 0x3eaa00` |
| Android ARM64 | `0x4c4964` | `0x4c49a0 → 0x4b5bb0` | `0x4c4a38 → 0x41e8a0` |
| Windows | `0x1800ceec0` | `0x1800ceefd → 0x1800b8bd0` | `0x1800ceff3 → 0x1800fce30` |
| macOS x86_64 | `0x54900` | `0x5493b → 0x41d90` | `0x54a21 → 0x5ab20` |
| macOS arm64 | `0xf6f60` | `0xf6f9c → 0xe3c3c` | `0xf7028 → 0x10f730` |

〔观测〕Android `0x4b5be8 → 0x3873d4` 内的 `0x387430` 与 Windows `0x1800b8c07 → 0x180150280` 内的 `0x1801502ef` 查询 `AudioStreamMp3` 类型，随后调用 `ResourceLoader::load_full`。两份 Mac 符号直接给出 `AudioStreamMp3, &str`。〔逐位〕普通、视频 Linux 优化玩家库及 Android ARM64 的一份 API 24 链接样本（SHA-256 前缀 `4b1f9908`）传入的六个字符串逐字节一致。逐库在内存等长交换 `spark`、`unpop` 路径后只变这两项，恢复后再比。开发工程可从 `assets/sounds/` 加载，单独核对实际前缀。

〔观测〕[采样验证](../tools/audio_wav_pair.py)在两份 Mac 符号中读到 `Map<WavSamples<&[u8], i16>, GraphwarAudioControl::new::{closure#0}>` 收集进 `Vec<i16>`。x86_64 的 `0x54a6e / 0x54af7 / 0x54be3` 和 arm64 的 `0xf705c / 0xf70a4 / 0xf7110` 依次进入读取器、收集器、使用 `new::{closure#1}` 的 `Rc::new_cyclic_in`。收集器 `0xe4620 / 0xa35f4` 对首样本和后续样本都原样写入 16 位值。两处取样失败均走 `hound::Error` 的 `unwrap_failed`，位置为原版 `247:71`。读取器构造失败落在 `245:41`。

〔推断〕据闭包所属方法、序号和失败调用恢复在 `new` 内按样本 `map(|s| s.unwrap())` 后收集的写法。原源码的局部变量与语句拆分未知。单独提取解码、把第一次闭包留给循环引用的中间构建在闭包身份检查处被拒绝。

〔逐位〕重新执行 Linux 原库的 13 项夹具。两份优化玩家库分别在循环引用构造前截取五例 PCM，含空数据、双声道和 8 位输入，样本全同。〔观测〕另四例读取失败先写标准错误两次，三例取样失败不经过该分支，分别落在复原端 `405:33` 和 `406:57`。第 13 项缺少按钮只重跑原库，玩家侧这项探针停在查找按钮之前。这里未比较解码前后的输入所有权，后续差异见[§373](#373-音频构造时的-wav-缓冲寿命)。见[§199](#199-音频构造器与静音按钮查找范围)。

〔逐位〕[场景启动](../tools/audio_start_scene.py)对开发库、带符号调试玩家库各跑八组，每端 192 步、40 份界面和配置快照，130,109 个 PCM 样本的 SHA-256 均为 `4143c0f915bed79a7fdb638750a7b429c7bfc07aac3339802134557a3ac7d9f0`。优化玩家库另比 40 份快照。[播放测试](../tools/audio_frame_scene.py)本次调试玩家库与原版的水平轨迹各 4,991 帧，斜线分别 12,415 和 11,007 帧，各自共同前缀的立体声数据逐位一致。〔未知〕缓冲填充受调度影响，这项没有测声卡输出或端到端延迟。

复跑使用 §287 的 `L`、`V` 指向两份保留符号的优化库。场景检查只开放回环，在新建目录中复制由同版 `./build.sh --build-only` 从自备原包生成的工程。

```bash
P=.reference/venv/bin/python
# A 指向保留符号的 ARM64 Android 玩家库，缺少它时只去掉 --android-player "$A"，不计 Android 玩家端。
"$P" -B re/tools/audio_resource_paths.py --check --cross --player "$L" --player "$V" --android-player "$A"
"$P" -B re/tools/audio_wav_pair.py --check --macos --player "$L" --player "$V"
D=$(mktemp -d "$PWD/.agent-work/sound.XXXXXXXX")
cp -a .gw2-build/client "$D/client"
cargo build --offline --locked -p gw2-rebuild --no-default-features --features player-build --lib --target-dir "$D/target"
cp "$D/target/debug/libgw2_rebuild.so" "$D/client/"
for tool in audio_start_scene audio_frame_scene; do
  "$P" -B "re/tools/$tool.py" --check --player --client "$D/client"
done
"$P" -B re/tools/audio_exit_scene.py --check --client "$D/client"
"$P" -B re/tools/replay_start_scene.py --check --trace-debug --client "$D/client"
```

## 369. 优化构建中的调用位置和关卡流程

〔观测〕§368 改动后，用同一 rustc 1.99.1 编译的 Linux 普通库 `6cc576bf` 和视频库 `f781b51b` 出现了几处不同的内联与寄存器分配。下表地址均为这两份**复原库**中的位置。旧样本另取 `387630b3` 源码的 `2fb0b7e3` 和 `99229b10`。对照保留实际跨越的调用与参数，不能把探针恢复工作记成新增的原版函数。

| 场景 | 定位与复测范围 |
|---|---|
| 机器人取种与结果投递 | 两版都在具名线程闭包中定位构造和两种搜索，发送点分别为 `0x3dfec4`、`0x48680a`。此时只能把闭包入口记作工作开始。普通版通过 22 组固定时钟、7 组模拟延迟，并复核结果交付。 |
| 字号与按键 | 普通版从 `0x439f79` 取场景方法表的 10183 号槽。检查 `Control` 调用的接收者、`font_size` 键和有符号数值。视频版 `0x44cb70` 直接进入 `substr`，记录 Unicode 起点、上限和原始缓冲。两版均测 73 帧、每侧 1,140 项输入观测和 2,268 组常规按键。〔逐位〕60 组字号的 `i32` 和 Linux、Android 原库相同。 |
| 商店与历史面板 | 旧探针把模拟按钮存储指针写作固定编号，视频版内联借用后访问失败。改用独立可借用的模拟实例，四份库各重测五组缺项和 57 个按钮的注册顺序。普通库从 `rbp` 取面板，先从帧入口执行到后端借用，确认寄存器确实指向根节点，再比较八段共 48 帧的状态和标签调用。 |
| 断线 | 普通版 `0x4cbbdb` 写上次阶段，`0x4cbbde` 从 `[rsp+0x10]` 取回入口保存的根指针，`0x4cbbe3` 才读取日志器。核对保存位置和实际指针。四份库各 238 例的事件、借用、槽位、模式和文字一致。 |
| 保存视频 | 视频版 `0x4b2583 → 0x411d10` 直接调写入器。保留外层的错误转换、日志和释放，只模拟写入器结果。新旧视频库各 19 组、44 项观测相符。无编码器的库不适用。 |

〔观测〕在隔离回环下，`windows_classdb.py` 对照原版 Windows 类表，复原版的 12 类、25 个方法和归档的 27 项场景观测通过，HTTP 客户端先关闭或保持连接时都正常退出。此次两次另加 `--reference-scene`，原版 DLL 都在临时 Wine 环境报告信号 11，这两次未计通过。是否与 §101.2 记录的退出问题同因仍未知。

〔观测〕[关卡流程](../tools/dual_end_pilot.py)先因旧玩家库 `3dbd7035` 的摘要失配而拒绝。用当前普通库和 2.0.60 原库重新采集到独立文件。与 `51632f6a` 的四行逐键比较，只有库标识、复原库摘要和原始观测不同。每组对齐 177 项，均为 `same_policy_divergent_inputs`。实际出生点、时间和提交公式可不同。另起一次双端对照，四组严格检查和本轮复原库摘要均通过。严格摘要检查只适用于同一构建产物，不能据此推断两端输入或物理轨迹一致。

复跑沿用 §287 的两份优化库。最后一项需要独立回环，给相同文件加 `--strict-rebuilt-sha` 可另核对归档的复原库摘要。

```bash
for lib in "$L" "$V"; do
  for tool in hud_panel_lifetime grid_item_lookups grid_callback_order input_signal_lifetime input_size_peer input_turn_transitions keypad_dispatch disconnect_phase; do
    "$P" -B "re/tools/$tool.py" --check --player "$lib" || exit 1
  done
done
"$P" -B re/tools/bot_worker_entropy.py --check --player "$L"
"$P" -B re/tools/bot_setup_delivery_player.py --check --live-reference --player "$L"
"$P" -B re/tools/media_frame_paths.py --check --player "$V"
"$P" -B re/tools/dual_end_pilot.py --check --rebuilt-so "$L"
```

## 370. 音频探针首帧和安装时机

〔观测〕[原回放选择场景](../tools/replay_start_scene.py)在根节点挂载后发出就绪标记。若等待安装时仍逐帧让出执行权，安装过程可以和根帧重叠。现在只在[音频逐帧跟踪](../tools/audio_frame_scene.py)中暂停主线程，挂钩刷新后放行。每个根帧必须完整进入、退出一次音频处理。点击前至少有三个无客户端帧。单纯观察 UI 的路径保持原来的逐帧等候。

〔观测〕以 `d45789c7` 的 Linux 开发库和无诊断调试玩家库分别与 2.0.60 比较，每端每条轨迹均先有三个空帧，暂停九帧，四次单发位于 20、101、150、176 tick。另在开发库对照两侧将挂接推迟 550 ms，仍有相同的三个空帧。仅在开发库让测试端一直不发放行标记，十秒后场景以 6 退出，未提交结果。

〔逐位〕两对正常跟踪和一对延迟跟踪中，水平线每对共有 4,991 个立体声帧，斜线每对共有 10,879 个，公共前缀每声道相同。斜线复原侧分别有 11,007、11,007、12,415 帧，混音总长度有别。〔未知〕§357 首次异常发生时的线程和阶段仍无历史记录，C-32 保留。

从独立回环环境运行，两个目录各含已导入的场景与对应调试库。

```bash
"$P" -B re/tools/test_audio_frame_scene.py
"$P" -B re/tools/audio_frame_scene.py --check --client "$DEBUG_CLIENT"
"$P" -B re/tools/audio_frame_scene.py --check --player --client "$PLAYER_DEBUG_CLIENT"
```

## 371. Android 纯玩家构建和启动

〔观测〕[复算步骤](18-build.md#41-android-arm64-纯玩家库与本地调试包)。从 `d45789c7` 新导出无 `re/` 的源码及独立构建目录。NDK r27c、扩展 API 29、无视频编解码，ARM64 `.d` 仅含 82 个 `src/` 输入（含 `lib.rs`）和 3 个 `compat/` 输入，导入用的 Linux x86-64 宿主库多一个信号适配。扩展 SHA-256 为 `7e14179952811c240a50d29bf247b61d4715e3dd3c5fcda22e973634452d7c5e`。这是单次构建标识，不作不同路径构建的固定摘要。

〔逐位〕两份本地调试包内的扩展均与导出前逐字节相同。[资源检查](../tools/android_resources.py)与生成目录逐条比对 144 个贴图和字体入口及目标、五个 MP3 导入缓存和一份原始 WAV。MP3 的五份映射按导出格式比较，移除 `[deps]` 及其后内容，末尾为换行与 NUL。全部是合成素材。两包条目名相同，只有清单和三份签名文件内容有别。[二进制清单与 aapt2](../tools/check_android_apk.py) 的节点、属性和引用 ID 均经核对，两份清单解析后只差 `INTERNET` 请求。

〔观测〕标准 Android 调试模板的最低与目标 SDK 是 24 和 36。两个包均通过 `apksigner verify` 和 `zipalign -c -P 16 4`。扩展、引擎和 C++ 运行库的 ELF 加载段满足 16 KiB 对齐。`aapt2` 仍警告资源表列出的 `themed_icon.xml` 不存在。清单的图标引用为 `0x7f0a0000`，对应导出的 `icon.xml`，其内容与模板的 `themed_icon.xml` 相同。

〔观测〕将 `org.gw2rebuild.smoke` 装入本机 Waydroid，API 33、4 KiB 页、x86-64 宿主与 `libndk_translation.so`，每次安装后核对 APK 摘要。按有权限、无权限、有权限顺序，三次均为冷启动，均在进场景前关闭目录发现和崩溃上报。两次有权限均在第 4 帧输出 `GW2_SMOKE_READY Android arm64`。[临时检查](../tools/android_smoke.gd)复用[主场景断言](../../build_support/client_smoke.gd)，检查实际的根类、菜单、绘制器、字体、贴图、五种已缓存音效及可读的 WAV。无权限时在 `graphwar_logger.rs:65` 观察到 `PermissionDenied` 和占位节点，未达到就绪条件。每次均卸载临时包。〔未知〕未覆盖 ARM 手机、16 KiB 设备、完整对局、合成素材之外的视觉保真或原版 APK 启动。容器的 GLES3 后端仍提示不支持 2D MSAA。

## 372. Android 日志启动与玩家配置

〔观测〕[日志探针](../tools/android_logger_init.py)从 2.0.60 ARM64 原库 `INode::init` 的 `0x399dd0` 执行到日志器 `0x45bce0`。保留实际参数解析、地址转换、`tiny_http` 和 `TcpListener` 的进入顺序，替代系统调用与线程创建。默认、显式端口 0、54321 和非法字符串各测六条路径。默认及解析失败首选 46868，首次监听失败后改用 0。首选为 0 时若失败仍会重试一次。成功可见线程本地槽写入并到达后端构造 `0x407d08`。两次均失败时先到 `0x836d90` 的 `unwrap_failed`，定位为 `graphwar_logger.rs:44:64`。这 24 条轨迹均未打开真实监听。§371 的容器异常仅见于复原包，原发行包权限和 Android 系统调用失败点不能由此反推。

〔逐位〕[配置探针](../tools/android_profile_pair.py)执行 Android 原库 `GraphwarPlayerConfig::new`（`0x3914f4`）、`load`（`0x3917d4`）和 `save`（`0x392388`）等入口和 §371 的玩家库。28 项构造、10 项保存、49 步变更、9 步连续操作的字段、保存入口状态、调用顺序和提交的 UTF-8 字节相同。每侧进入保存 33 次，写打开失败 12 次，提交 21 次共 2,091 字节。42 次关闭并减引用，其中 41 次在两者之间释放非空文本。Android 构造中有 10 项保存外观与 Linux 用例的预期不同，按 Android 原库单独比对。

〔观测〕此处模拟 Godot 文件、环境、字符串转换和引用计数接口。没有实际写入设备存档，未测全部后继操作。可另传 `--previous` 指向指定的旧版库作为反例，41 条轨迹在文本释放等观测上有差异，状态与文件调用仍匹配。

## 373. 音频构造时的 WAV 缓冲寿命

〔观测〕Linux 原版 `GraphwarAudioControl::new` 取回 Godot 字节数组后，非空输入先按原长度申请独立缓冲（`0x4bfc28`），再复制（`0x4bfc4a`）。`0x4bf6ad` 释放数组，`0x4bf6c3` 将副本传给读取器。空输入跳过分配和复制，仍释放数组，读取器收到 `(1, 0)`。成功时控制器向后端订阅四次，随后 `0x4bfb7f` 释放副本。这里的输入副本与解码所得 `Rc<Vec<i16>>` 是两块不同的内存。

〔逐位〕[Linux 探针](../tools/audio_wav_pair.py)重跑原库 13 组，并用前 12 组对照普通和视频玩家库（本次 `b737776d`、`0f596573`）。[Android 探针](../tools/android_wav.py)对照原库 `0x4c4964` 与 ARM64 玩家库。释放原数组时清空它指向的非空数据，随后逐字节核对读取器的输入，五组成功样本的 PCM 全同。〔观测〕四组在读取时失败，三组在取样时失败。Android 原版的读取、首样本和后续截断分支分别从 `0x4c4b54`、`0x3b4340`、`0x3b4300` 进入错误处理。成功时还核对了订阅名称、顺序和弱计数 3 至 6。玩家库在构造循环引用时用替身接续，订阅只观测到后端入口，失败用例停在展开栈之前。

〔观测〕§368 的两份旧 Linux 库和 §371 的 Android 库能解出同样的样本，却把原数组直接交给读取器，均未通过新增的寿命检查。〔推断〕用 `to_vec()` 后以 `as_slice()` 解码可重现上述路径。仅凭二进制无法区分产生相同代码的源码写法。

〔观测〕[Windows](../tools/windows_wav.py) 在 DLL 的 RVA `[0xceec0, 0xcf7c3)` 复核分支和参数流。[Mac](../tools/macos_wav.py) 核对 2.0.60 的 x86_64 和 arm64 以及三个历史版本的双架构。2.0.60 中复制、释放数组、进入读取器和成功后释放副本分别见 `0x54fb7/0x54a58/0x54a6e/0x54d7a` 和 `0xf7474/0xf704c/0xf705c/0xf72a0`。静态检查分别拒绝 11 和 24 个在解码指令记录上构造的反例。未在 Windows 或 Mac 上运行这批音频用例。

```bash
# L、V 分别为带符号的普通和视频 Linux 玩家库，A 为 Android ARM64 玩家库。
P=.reference/venv/bin/python
"$P" -B re/tools/audio_wav_pair.py --check --macos --player "$L" --player "$V"
"$P" -B re/tools/android_wav.py --check --player "$A"
"$P" -B re/tools/windows_wav.py
"$P" -B re/tools/macos_wav.py --history --negative
```

## 374. 外观控件的类型和子节点数组

〔观测〕Linux 2.0.60 的 `0x4f57d0` 先借用 `GraphwarButton` 四次以设置图标、拉伸、鼠标过滤及滚动传播。[§363](#363-外观按钮的借用和点击顺序) 的第二次可变借用释放后才克隆列表。皮肤按钮在这时转为 `Control`。脸和帽子实例化为 `Control`，用副本转 `Node` 递归查找 `Button`，原控件交给插入函数。查不到商品图标时，后续步骤不会发生。[建表](../tools/grid_item_lookups.py)及[回调](../tools/grid_callback_order.py)用两种 Linux 玩家库核对了 57 个按钮。

| Linux 原库位置 | [行和子项探针](../tools/grid_rows_pair.py)记录的顺序 |
|---|---|
| `0x4f7bb0` 插入已有行 | `0x4f7c6b` 读行一次，`0x4f7e2a` 释放该行子数组，`0x4f7f15` 在同一行加控件，`0x4f7f37` 释放外层数组 |
| 空容器或行全满 | `0x4f7d04` 先释放外层数组，`0x4f7d0c` 建行，`0x4f7db8` 追加控件，`0x4f7f8f` 挂行 |
| `0x4f8330` 刷新 | `0x4f837a / 0x4f8419` 取两层数组，逐项克隆后在 `0x4f8550` 查背景按钮，命中则 `0x4f85c6` 借用后设图标。`0x4f862f / 0x4f865b` 逐层释放 |

〔观测〕两种插入都先克隆 `Control` 再转为 `Node`，新建的 `HBoxContainer` 挂载时同理。探针核对传给 `add_child` 的持有式参数。普通和视频库各跑已有空位、全满、无行、刷新未命中、首个背景命中五组。末组只比到首个 `upcast_ref`，其余比到返回。以 `4a9d30b6` 的两库作反例，五组均有差异，包括重复取行、传借用参数、提前读完全部子项和额外强转。〔推断〕直接传类型各异的子类引用、由 Godot 绑定执行转换能产生所见顺序，无法据此还原唯一的泛型声明。

〔观测〕[缺节点](../tools/player_node_misses.py)复查 26 组人工缺失。另在隔离存档下复跑 [§363 的场景](../tools/player_profile_order_scene.py)，包括引擎返回节点后的类型检查。普通与视频库各 15 次操作，均有 10 次写入、4 次打开失败和 1 次仅预览。模拟测试替换了引擎端点，实际场景只覆盖所列输入。

```bash
# L、V 为普通和视频玩家库，C 为各自的完整 Godot 工程。
"$P" -B re/tools/grid_rows_pair.py --player "$L" --player "$V"
# 保留旧库时可再加 --previous "$OLD"。另跑 §363 的命令。
```

## 375. 移动端和其他桌面平台的外观建表

〔观测〕[Android ARM64](../tools/android_grid.py) 在模拟器执行原版 `0x39b42c..0x39b4fc` 的初始化片段、`0x44ded0` 建表和 `0x44fe3c` 刷新入口。对照 14 组，含两组完整加载、11 组缺项解包失败及一组已存皮肤无底图。原版和玩家库分别按各自源码行列复核失败点、已插入项和调用顺序。完整加载时有 57 次订阅、376 次一般类型检查和 2 次引用建立、100 次解引用。原版另有 102 次 `RefCounted` 检查，当前绑定没有，探针逐项核对这个差异。其余受测顺序在 `7126453c` 中一致，旧库 `7e141799` 有 13 组不同。首个容器缺失时尚未操作按钮。未在 Android 真机上触发上述分支。

〔观测〕[Windows x64](../tools/windows_grid.py) 以 PE RVA `0x39bd0 / 0x3c080 / 0x3c540 / 0x3c820` 执行原版四个方法，核对 Linux 夹具十组及四个补充输入。正常为 57 个控件、19 行、42 次背景写入。缺背景按钮时仍挂满 19 行，写入为零。拒绝六组篡改的调用记录。这里只模拟 DLL，未在 Windows 桌面复跑画面。

〔观测〕[Mac 静态核对](../tools/macos_grid_types.py)覆盖 2.0.60 和 2.0.53、54、57 的双架构。2.0.60 皮肤转换点为 x86_64 `0x648b0`、arm64 `0x11b070`，已有行的 `Control` 克隆分别在 `0x66a2f / 0x11ca48`。每个切片在移除五个选定调用的独立反例中均拒绝缺项。未执行 Mach-O，历史版本只作旁证。

```bash
# A 为保留符号的 Android ARM64 玩家库，旧库可选 --previous。
"$P" -B re/tools/android_grid.py --check --player "$A"
"$P" -B re/tools/windows_grid.py
"$P" -B re/tools/macos_grid_types.py --history --negative
```

## 376. 原版绑定的方法表与选项

〔观测〕Android 2.0.60 的 45 个 gdext 路径引用中有 39 种不同路径，包含 `gdext-067f4b88e7bd088f/477501f`。[固定提交](https://github.com/godot-rust/gdext/commit/477501f5318e9a46535dd5a187a9dd7eb1fc9d36)的七个绑定包写作 0.5.4。API 来自 `godot4-prebuilt` 的 `release-v0.5` 分支，版本约束从 0.5.0 起。仅凭这些路径还原不了原始 Cargo.lock，也不能把 Git 代码等同于注册表同版本的包。

〔观测〕[ARM64 静态核对](../tools/android_method_tables.py)在 `0x7eb3b0`、`0x7ee508` 取 `v4.6.stable.official`，`0x7ee518` 取 `balanced`。提交中的默认值和显式 `api-4-6` 均可产生 4.6。`0x7f2b3c` 有五个 `load` 符号别名，分别属于内置类型方法和 Core、Servers、Scene、Editor 四张类方法表。各自存储位置由调用者区分。两个线程局部计数写回在 `0x7f2bac` 和 `0x7f2be0`。

- `Control::accept_event` 在 `0x7d6280` 查类方法，命中转 `0x7d6370`，未命中在 `0x7d62e4` 调装载器。`Array::size` 在 `0x7c2820` 查内置类型方法，未命中在 `0x7c2888` 调另一个装载器。
- 同一份库的接口表、内置生命周期表和工具函数表有 176、277、113 个间接调用点。方法按需取得不意味着全部表都按需装载。这里统计的是静态位置，动态测量见 §378。

〔观测〕[PE 与 Mach-O](../tools/desktop_method_tables.py)独立核对方法键、查找、命中、缺项加载和 API 版本。以 `AudioStreamPlayer::is_playing` 为例，地址为 Windows RVA 或单个 Mach-O 切片的虚拟地址。

| 2.0.60 | 入口 | 查找 | 命中目的地 | 缺项装载器 |
| --- | --- | --- | --- | --- |
| Windows x64 | `0xcf9c30` | `0xcf9cca` | `0xcf9dfb` | `0x12cd0c0` |
| macOS x64 | `0x524bf0` | `0x524c92` | `0x524dba` | `0x52e630` |
| macOS arm64 | `0x462288` | `0x46230c` | `0x4623fc` | `0x471f88` |

〔推断〕这些行为与 `lazy-function-tables` 一致。另复查 2.0.53、54、57 双架构和早期 Windows 样本，历史版本只作比较。〔未知〕发行工程显式指定的特性列表与构建参数。

复跑使用本地原版、项目 Python 环境、GNU c++filt、LLVM 和两个本地 Git 库。首次准备可在空目录按下列提交取对象。工具离线校验提交树和对象，后面各节沿用这些变量。所有输出均放在新目录。

```bash
P="$PWD/.reference/venv/bin/python"
U="$PWD/.reference/upstream"
D=$(mktemp -d "$PWD/.reference/gdext-check-XXXXXXXX")
G=477501f5318e9a46535dd5a187a9dd7eb1fc9d36
A=3a0f8c3db2157974b18e14acb1d082ea4b6dcf5c
mkdir -p "$U"
# 仅在本地没有对象库时执行以下四条
git init --bare "$U/gdext-477501f.git"
git -C "$U/gdext-477501f.git" fetch --no-tags --depth=1 https://github.com/godot-rust/gdext "$G:refs/heads/base"
git init --bare "$U/godot4-prebuilt-3a0f8c3.git"
git -C "$U/godot4-prebuilt-3a0f8c3.git" fetch --no-tags --depth=1 https://github.com/godot-rust/godot4-prebuilt "$A:refs/heads/base"
"$P" -B re/tools/gdext_probe_build.py --sources-only --out "$D/pinned"
"$P" -B re/tools/android_method_tables.py --sources "$D/pinned"
"$P" -B re/tools/desktop_method_tables.py --sources "$D/pinned" --early
```

## 377. 用接口失败位置区分两份 API 包

〔逐位，限字段〕用相同的 `477501f` 生成器分别运行两个隔离的 `cargo check --offline --release`。输入一份是 [0.5.0 源码包](https://static.crates.io/crates/gdextension-api/gdextension-api-0.5.0.crate)（`e5748cc`），另一份是 [0.5.1 候选](https://github.com/godot-rust/godot4-prebuilt/commit/3a0f8c3db2157974b18e14acb1d082ea4b6dcf5c)。两者 `4.6/extension_api.json` 的 SHA-256 相同，实际要取的 176 个接口同名同序。区别在单独的 `gdextension_interface.json`。后者声明 179 项，三项带 `since_api = "4.7"`，生成了 Rust 源码，编译目标为 4.6 时不发起请求。

| 被排除的声明 | 0.5.0 相邻两项的失败行 | 0.5.1 相邻两项的失败行 | 0.5.1 被排除行 |
| --- | --- | --- | --- |
| `variant_get_type_by_name` | 1110 → 1116 | 1128 → 1141 | 1135 |
| `classdb_construct_object3` | 1778 → 1784 | 1803 → 1816 | 1810 |
| `classdb_register_extension_class6` | 1823 → 1829 | 1855 → 1868 | 1862 |

〔逐位，限受测值〕[原版 ELF 对照](../tools/gdext_interface.py)在 Unicorn 执行 Linux `0x8d0950` 和 Android `0x7eb5e0`。成功时为每个请求返回不同的非空标记，检查 176 个输出槽和尾部哨兵。另一次传空回调，再对 176 项分别只让一项返回空，止于 panic 入口。两库各 177 处实传文件行列与重定位还原的全集相同。0.5.1 全部吻合，0.5.0 的列相同，行分别早 18、25、32、39 行，各占 45、109、7、16 项。空回调失败位置在 `862:49`，0.5.0 是 `844:49`。

〔观测〕[桌面静态对照](../tools/desktop_interface.py)另查 Windows `0x12d7ee0`、macOS x64 `0x526440`、arm64 `0x46a650`。沿查找和空分支核对 176 个名字及 177 组消息、行列和重定位引用，均与 0.5.1 对应。各自拒绝调序、错间隔、错列和漏空回调四个反例。未在这三份映像上实测返回槽。

〔推断〕在两种输入和当前生成方式中选 0.5.1。生成相同接口的其他提交、私有改动和正式发行锁文件仍未知。该对照没有改玩家依赖。

〔观测〕[调用者勘误](../fixtures/v3_task_e_gdext.tsv)只影响 `0x8dc1c0` 的两项说明。Linux `0x8d3ce9` 调 `0x8d0950` 装载接口。`0x8d63f0` 经 `0x9bbc90` 到达，属于 `godot_ffi::toolbox::strip_module_paths`，七处直接调用 `RawVecInner::grow_amortized`。核对两处 `::` 分隔符、调用点和跨平台具名符号后，70 条全局分类均未改变。

```bash
# 另备源码包到 $U/gdextension-api-0.5.0.crate，脚本校验 Cargo 索引记载的 SHA-256。
# 需要本地有 7d5eee14 的 Cargo.lock 及离线依赖，沿用 §376 的对象库。
"$P" -B re/tools/gdext_interface.py --build "$D/ffi" --desktop
"$P" -OB re/tools/gdext_interface.py --check "$D/ffi" --desktop
"$P" -B re/tools/v3_task_e_gdext.py --check
```

## 378. 主线程启动时的随机状态

〔观测〕在 `5b8d4e63` 的同一份玩家源码上只改变 gdext 版本和 `lazy-function-tables`，再对同一组依赖更换 Rust 工具链。每次运行 [P5](../tools/gdext_startup.py) 都重新建立客户端副本，用固定输入、种子和回放对照 Linux 2.0.60。表中数值是首个业务事件之前主线程 `RandomState` 的 `k0` 总增量，序号从零起。原版每轮均为 32。

| 绑定 | 方法表 | rustc | 增量 | 其中表装载 | 其中 `StartupMessages` |
| --- | --- | --- | ---: | ---: | ---: |
| 0.5.5 | 预载 | 1.99.1 | 27 | 4 | 1 |
| 0.5.5 | 延迟 | 1.99.1 | 33 | 10 | 1 |
| 477501f | 预载 | 1.99.1 | 26 | 4 | 0 |
| 477501f | 延迟 | 1.99.1 | 32 | 10 | 0 |
| 477501f | 延迟 | 1.96.0，符号格式 v0 | 32 | 10 | 0 |

- 〔观测〕原版 `0x8bbfc2`、`0x8bc07b` 和 `0x8d3d16` 占前 3 项。`0x8cc8e7 / 0x8cc943` 在序号 3、5、11、14、29 各开始一对。延迟表有五个相同的装载实现，重建库的合并符号只显示其中一个名字。每次可能实写两次 +1，也可能合并写一次 +2。两次同一序位的 +1 不能通过校验。
- 〔观测〕预载改在 3、8、10、24 创建临时 `StringCache`。0.5.5 在最后多一次 `StartupMessages::default`，其 `once_emitted` 集合解释了这一个增量。两因素合计解释本次 32 与 27 的差。四个模式都逐位置核对调用点或符号及序位，保留链接器折叠的等价名称。
- 〔观测〕此后各有 212 个业务事件，含 140 个非正则事件。193 个按标签、阶段和轮询标记逐项相同。业务相对序号 `[120,139)` 的 19 次重新订阅只保证多重集相同。其中一轮对照的两份 32 对 32 样本中，这 19 项各有 17 个位置不同。这里没有证明自然种子、桶序、所有线程或整局结果一致。

[隔离构建](../tools/gdext_probe_build.py)从 Git 提交导出无 `re/` 源码。旧依赖组仅将七个 gdext 包及 API 包改为固定路径源，并将录制器两处 `is_godot_initialized()` 改用旧名 `is_initialized()`，两者均直接读 `BindingStorage::is_initialized()`。校验锁文件其余解析、rustc 直接输入、Cargo 的额外输入和生成文件内容。旧版 Linux 含 86 项项目输入、267 项固定绑定输入和 1038 项生成输入。Android 分别为 85、266、1038。后两类单独核对，不能算作复原源码文件。

```bash
# 沿用 §376。C 为已导入且自备资源的客户端目录，需有冻结回放、Frida 和本机 Godot。
export CARGO_HOME="$PWD/.reference/cargo-home"
B="$D/linux"
"$P" -B re/tools/gdext_probe_build.py --revision 5b8d4e63 --out "$B"
# TC96 指向已装 Rust 1.96.0 工具链。在子 shell 中指定 rustc 和 cargo。
(
  export PATH="$TC96/bin:$PATH" RUSTC="$TC96/bin/rustc" RUSTDOC="$TC96/bin/rustdoc"
  export RUSTFLAGS="-C symbol-mangling-version=v0"
  "$P" -B re/tools/gdext_probe_build.py --revision 5b8d4e63 --out "$D/linux96" --variant old-lazy
)
S=libgw2_rebuild.so
variants=(--eager "$B/eager/$S" --lazy "$B/lazy/$S" --old-eager "$B/old-eager/$S"
          --old-lazy "$B/old-lazy/$S" --old-lazy "$D/linux96/old-lazy/$S")
"$P" -B re/tools/gdext_startup.py --client "$C" "${variants[@]}"
```

## 379. 方法表布局和引用对象的两次检查

〔观测〕[Linux 与 Android](../tools/gdext_drop_checks.py)的原版外观建表在正常插入路径上各有五个静态解除引用位置。以下取第一处。指令内联或复制会改变静态位置数，不能以此推算动态调用次数。

| 步骤 | Linux x64 | Android ARM64 |
| --- | --- | --- |
| `upcast_ref` 的类型检查 | `0x4f5d55 → 0x405d20` | `0x44e270 → 0x3835d8` |
| 调 `RefCounted::unreference` | `0x4f5d5f → 0x88d750` | `0x44e278 → 0x7d3aa4` |
| 方法键查询 | `0x88d7e4 → 0x8c68e0` | `0x7d3b28 → 0x7e29ec` |
| 包装函数内 `validated_object` 检查 | `0x88d91c → 0x889180` | `0x7d3c38 → 0x7ae49c` |

〔逐位，限方法键〕两边均用 `RefCounted`、`unreference` 和 `2240911060`。〔观测〕§378 四组合把原因分开。477501f 在调用前与包装函数内各做一次检查，0.5.5 的这两次检查都没有。方法查找则随延迟特性切换，预载直接读索引 223。检查次数与查表方式不能互相替代。§375 的模拟在包装函数入口接管，只比较了外层检查。

〔观测〕[布局校验](../tools/gdext_layout.py)先核对玩家库导出、BINDING 符号大小和唯一 GOT 重定位，再在独立 Unicorn 内存里分别走未初始化和就绪两条分支，检查四张类表的实际写入。受测重建 ELF 的预载与延迟模式分别为下表所示。不要外推至其他文件或编译配置。

| 模式 | BINDING 大小 | 就绪字节 | 类表步长 | Scene 起点 |
| --- | ---: | ---: | ---: | ---: |
| 预载 | `0x12f0` | `+0x12e8` | `0x18` | `+0x1298` |
| 延迟 | `0x14f8` | `+0x14f0` | `0x80` | `+0x1368` |

把预载的就绪位置写进延迟布局会覆盖 Servers 表头。以下检查还要求错误布局、错误防护分支和错误表位置等反例被拒绝。保留正常玩家依赖，避免旧探针误读内存。

```bash
# 沿用 §378，NDK 指向 Linux 主机上的 Android NDK r27c。
# ANDROID_WORK 指向 7d5eee14 按 18-build.md §4.1 生成的 --build 目录。
# 以下 A 为常规 Android 玩家库，覆盖 §376 的 Git 哈希。
A="$ANDROID_WORK/target/aarch64-linux-android/release/libgw2_rebuild.so"
"$P" -B re/tools/gdext_probe_build.py --revision 7d5eee14 --out "$D/android" \
  --android-ndk "$NDK" --variant old-lazy
AL="$D/android/old-lazy/$S"
gen=()
for f in "$B"/{old-target,current-target}/release/build/godot-core-*/out/classes/ref_counted.rs
do gen+=(--generated "$f"); done
"$P" -B re/tools/gdext_drop_checks.py "${variants[@]}" --old-lazy "$AL" "${gen[@]}"
"$P" -B re/tools/gdext_layout_controls.py --eager "$B/eager/$S" --lazy "$B/lazy/$S" --android "$A"
PYTHONPATH=re/tools "$P" -B -m unittest test_gdext_probe
```

## 380. Android 商店和档案的引用检查

〔观测〕用 `7d5eee14`、Rust 1.99.1 和 §379 的两份 ARM64 库继续执行原版与复原端机器码。`A` 是常规 0.5.5 玩家，`AL` 是 477501f 延迟表候选。下表的 `ready` 范围始于档案克隆前，止于本段解除借用。候选把载入循环内联到 `ready`，所以载入列给出首次容器分支。各地址仅对应本次构建。

| ELF 的 SHA-256 前缀 | ready 片段 | 载入 | 刷新 |
| --- | --- | --- | --- |
| 原版 `8a612e95` | `0x39b42c..0x39b4fc` | `0x44ded0` | `0x44fe3c` |
| 常规 `caa44560` | `0x39e48c..0x39e564` | `0x4484dc` | `0x448fc4` |
| 候选 `9bbd82dc` | `0x430cd8..0x431518` | `0x430dac` | `0x41f2e4` |

- 〔观测〕[商店](../tools/android_grid.py)的 14 组先核对容器、入槽、订阅和中途退出，11 组解包失败分别核对两份源码各自的行列。正常载入原版有 1475 个跟踪事件，其中 376 次一般类型检查、57 次订阅，另有 102 次外层 `RefCounted` 检查，紧接着分别建立 2 次和解除 100 次引用。候选在 14 组里均直接比较完整序列。常规库只在明确核对缺少的检查后比较其余事件。历史 `7e141799` 在这之外仍有 13 组不同。
- 〔观测〕[档案](../tools/android_profile_pair.py)分别运行 28 组新建、10 组保存、49 组修改和 9 组连续切换。原版 `0x391dc4` 和 `0x39274c` 各 21 次调用 `0x3835d8`，候选 `0x3e9698` 共 42 次，常规库为零。检查发生在文件关闭和临时文本释放之后，8 字节后调解引用。三者都记录到 42 次关闭与解引用、21 次写入和 12 次写打开失败。〔逐位〕21 次写入的 2091 个 UTF-8 字节一致。
- 〔观测〕[反例](../tools/android_player_controls.py)在独立模拟内存跳过候选 `0x41f418` 的分支，商店自零起第 1472 个事件出现首差。去掉档案检查、交换两种布局的声明也会被拒绝。以上调用终点使用模拟文件、句柄和引擎返回值。没有测量 Android 设备上的显示或磁盘。

```bash
# 沿用 §379 的 A、AL、P。A 来自 7d5eee14 的 android_player.py --build。
"$P" -B re/tools/android_grid.py --check --player "$A" --old-lazy "$AL"
"$P" -B re/tools/android_profile_pair.py --check --player "$A" --old-lazy "$AL"
"$P" -B re/tools/android_player_controls.py --player "$A" --old-lazy "$AL"
```

## 381. 内联的文件读取和 WAV 解析

〔观测〕[路径追踪](../tools/audio_resource_paths.py)在引擎读取前比对五个流及一份 WAV 的实参。原版 Android 构造器 `0x4c4964` 调 `0x41e8a0`。§380 常规库的 `0x42d9ac` 已内联 `FileAccess::get_file_as_bytes`，`0x42da7c` 转换字符串参数，`0x42daf0 → 0x3e4cc4` 进入静态方法分派。只给 Scene 表索引 11077 设置有效方法，要求先过线程检查，核对类名、方法名、空实例和 `x7` 所指实参。清空该项会失败。候选 `0x3951cc` 中仍调用 `0x4713ac`。

〔观测〕[解码](../tools/android_wav.py)单独在文件返回边界提供 12 组字节。候选对 WAV 读取器做了另一处内联。`0x3964bc` 复制文件，`0x3952dc` 释放引擎数组，`0x395318` 起在保留的副本上解析，`0x395f10` 收集样本。比较执行顺序而非地址大小。4 组在表头失败，3 组在迭代器失败，分别核对失败前的取样次数。〔逐位〕其余 5 组的解码样本相同，包括空数据和 8 位无符号输入。没有调用声卡。

〔观测〕§380 的反例脚本还会单独移除数组释放、改变 RIFF 输入、扰动切片和格式检查、移除成功路径的副本释放。三份独立生成的候选 `9bbd82dc`、`3342957c`、`c05b5f61` 在完整输入通过后均拒绝这五处改动。它们用于检查地址变化，不能当作三种设备。

```bash
# 沿用 §378–380。需要本地各端发行包及带符号的玩家库。F 在下一节也会用到。
F="$D/linux-grid"
"$P" -B re/tools/gdext_probe_build.py --revision 7d5eee14 --out "$F"
"$P" -B re/tools/audio_resource_paths.py --check --cross --player "$F/old-lazy/$S" \
    --android-player "$A" --android-player "$AL"
"$P" -B re/tools/android_wav.py --check --player "$A" --player "$AL"
```

## 382. 四种绑定下的节点和外观行

〔观测〕§381 的四份 Linux 玩家库使用同一组源码。另在 §378 的 `5b8d4e63` 四个变体和 Rust 1.96.0 旧绑定延迟表变体复核节点查找。身份由 `BINDING` 大小、初始化写入和重定位确认。在延迟表上误写 `+0x12e8` 会让首次读取子节点进入未初始化路径。

- [节点查询](../tools/node_query_pair.py)核对原版 31 个调用者的 51 条分支、15 种名字。按内层分支与名字组合去重，`5b8d4e63` 五库各配对 39 组，`7d5eee14` 四库各配对 41 组。另各有两组 `GraphwarPlayerScreenControl::new` 对 `SkinBlock` 和 `PendingBlock` 的查询，没有配对。每组运行八个输入。〔逐位〕比较返回值已定义部分，成功时为 24 或 32 字节，失败时取 8 字节标签。〔观测〕比较递归遍历、转换、释放和两种失败路径。延迟装载先检查 Scene 表位置、类型、方法和签名再模拟缓存命中。Android 和两个 Mac 架构各 51 项是静态调用证据。
- [内联归属](../tools/node_query_inlined.py)仅在 `linux96` 开启。六处显示设置按两次调用的次序和布尔实参核对，三个容器查找还核对构造与刷新之间的三次调用。九处均追查 `None` 分支、解包失败入口和该次构建使用的源码行列。误用其他版本的行号会使证据失效。
- [屏幕表](../tools/screen_lifetime.py)从取得父节点后开始。每种 `7d5eee14` 变体各核对两种种子合计 10 次收集、150 次弹窗、420 次切屏和 8 次中途替换容器。旧绑定预载库 `5c60d2a2` 的 `ArrayIter::next` 在 `0x4c8680` 调 `0x44c7b0`，直接取得 `RawGd` 转换结果。此时在这个边界提供合成的对象指针和 ID，外围判断仍执行实际指令。
- [外观行](../tools/grid_rows_pair.py)先独立试探插入和刷新的首个类型检查。原版 `0x4f7bb0 / 0x4f8330` 的五组事件在四份库一致。`5c60d2a2` 插入时用 `RSI:RDX` 传容器，刷新用 `RDI:RSI`，另外三份相反。改变满行判据或第二个字的寄存器均会失败。历史 `4a9d30b6` 普通与录制库和 `5b8d4e63` 五个变体仍各有五组预期差异。首个命中背景的用例止于 setter 前的类型转换。子节点、名称和类型由模拟边界提供。
- 〔观测〕`5b8d4e63` 旧绑定预载库在 `0x4467a0` 内联新行构造，逐步核对类名、构造、实例 ID 和通知。Rust 1.96.0 的 `ClassId::to_cow_str` 在 `0x8bc4e0` 装入借用标记 `1 << 63`，在 `0x42367e` 处匹配。当前工具从返回方读取标记，扰动返回方或使用方都会被拒绝。
- 〔未知〕以上没有比对整个 `ready` 的根句柄来源，也未覆盖引擎中的实际对象销毁。

```bash
# 沿用 §378、§381，B 是 Linux 早期四变体，F 是改过外观行的四变体。
for mode in eager lazy old-eager old-lazy
do
    for dir in "$B" "$F"
    do
        "$P" -B re/tools/node_query_pair.py --check --player "$dir/$mode/$S" --cross
    done
    "$P" -B re/tools/screen_lifetime.py --check --player "$F/$mode/$S"
    "$P" -B re/tools/grid_rows_pair.py --player "$F/$mode/$S" --previous "$B/$mode/$S"
done
"$P" -B re/tools/grid_rows_pair.py --player "$F/old-lazy/$S" --previous "$D/linux96/old-lazy/$S"
"$P" -B re/tools/node_query_pair.py --check --player "$D/linux96/old-lazy/$S" --cross \
  --inline-grid --source "$D/linux96/old/src/graphwar_nodes.rs"
```

## 383. 启动时的同型转换与输入框借用

〔观测〕§198 验证了节点从哪里找。这里追踪传入查询的句柄。Linux 2.0.60 的 `GraphwarRootNode::ready` 在下列八次查询前复制 `Gd<Node>`，随后还对它做一次 `Node → Node` 转换。两步各自做 RTTI 检查。前四次执行到 `0x447d10`，在合成类型表下既能走动态类型相符分支，也能走拒绝分支。只写 `root.clone()` 会漏掉后一次检查和 `Upcast failed` 出口。复原端在这八处显式调用 `upcast::<Node>()`。

| 按出现顺序 | Linux 调用点 | Android ARM64 调用点 |
| --- | --- | --- |
| GraphwarFunctionInput | `0x3a30ef` | `0x39a924` |
| GraphwarPlane | `0x3a3489` | `0x39abc8` |
| PlayScreen | `0x3a396f` | `0x39af0c` |
| ScreensControl | `0x3a3ae4` | `0x39b038` |
| IAP_holder | `0x3a4106` | `0x39b5b4` |
| Ad_holder | `0x3a4199` | `0x39b624` |
| GraphwarAdSwitch | `0x3a422c` | `0x39b694` |
| VersionLabel | `0x3a46ba` | `0x39ba30` |

〔观测〕Linux 在 `0x3a3215` 另复制一份输入框。`0x3a3277` 和 `0x3a337b` 两次可变借用都取这份栈上副本，第一次已释放才做第二次。[前半段对照](../tools/ready_first.py)从 `0x3a2f78` 运行至 `0x3dc7f0` 的入口。原版和本轮普通、录制玩家库的正常路径均得到相同的 50 个事件，后端与纹理表强计数从各 1 到 5、2。旧库 `7d5eee14` 配 §381 的旧绑定延迟表（SHA-256 前缀 `cfd0eab2`）只有 41 个事件，缺四对转换事件及一次输入框复制，两个借用直接来自对象字段。

- 〔观测〕三份库各 14 例。首次窗口为空只跳过方向设置。另两处窗口缺失均停于 `graphwar_nodes.rs:8:62`。再核两处窗口类型拒绝、四处查询缺失和四处同型转换拒绝。旧库仅有前十种可执行情形。对三份库各去掉两处复制指令中的一处，六个反例均被检出。
- 〔观测〕[ARM64 对照](../tools/android_ready.py)核实八个名字和转换，原版目标 `0x47d970`。输入框借用操作数在原版为 `sp+0xf8`，本轮为 `sp+0x140`。§380 常规库 `caa44560` 仍取根对象 `+8`。单独去掉原版 `0x39a914`、`0x39a9f0` 或 `0x39b784` 的复制检查均失败。
- 〔未知〕拒绝同型转换是注入的异常条件。未见正常挂树的有效根节点触发它。原版错误位置为 `477501f` 的 `gd.rs:449:14`，这次用 0.5.5 编译，位置为 `431:14`。这些片段不涵盖整次引擎启动。

`P` 为带 Unicorn 和 Capstone 的 Python。`N`、`V`、`A` 分别指未剥符号的普通 Linux、录制 Linux、Android ARM64 的 release 玩家库。下文实测的 SHA-256 前缀依次为 `d5e33fd0`、`ed665579`、`c2b299bd`。Linux 用 Rust 1.99.1，分别以 `--no-default-features --features player-build` 和 `--features player-build` 构建。Android 用 NDK 的 API 24 目标。

```bash
"$P" -B re/tools/ready_first.py --check --negative --player "$N" --player "$V"
"$P" -B re/tools/android_ready.py --check --negative --player "$A"
```

## 384. 控制器、容器与音频的交接顺序

〔观测〕[控制器片段](../tools/ready_copies.py)检查传给对局、战役、大厅、玩家、回放和音频控制器的根句柄。构造器和释放器在入口接管，故障注入只改 Unicorn 内存。Linux 2.0.60 进入音频构造前的顺序如下。

| Linux | Android ARM64 | 动作 |
| --- | --- | --- |
| `0x3a433d` | `0x39b740` | 取得后端可变借用 |
| `0x3a434c` | `0x39b750` | 增持纹理表 |
| `0x3a4386` | `0x39b784` | 复制根节点 |
| `0x3a439c` | `0x39b798` | 进入音频构造器 |
| `0x3a43a4` | `0x39b7a8` | 释放借用 |

〔观测〕复原端现在将根节点按引用交给 `mount_audio_control`，借用后端后再复制。Linux 交叉回放控制器槽为空、强计数 1、强计数 2 三种情况，静音开关两态，后端借用正常或冲突，两份本轮玩家库及原版各 12 例。冲突时停在借用，纹理表未增持、未复制音频父节点。强计数 1 的旧对象才进入最终释放。六处独立扰动分别覆盖复制、释放、计数及句柄参数，均被拒绝。Android 也验证了成功和借用冲突，未运行上述完整的回放槽组合。

〔观测〕[容器片段](../tools/ready_holder.py)从原版 `0x3a4160` 启动。`0x3a41d1` 从根节点递归找 `Ad_holder`，`0x3a42f8` 从窗口递归找 `GraphwarAdSwitch`。普通玩家库的 `0x4e7b95` 调外层，录制库在 `0x4824d4`、`0x482504` 内联取树和窗口，再从 `0x48255b` 调递归入口。三库各测 11 例。缺容器仍可找到开关。开关查找失败时容器已写，开关槽未写，原版止于 `graphwar_root_node.rs:1375:111`。分别注入两处转换拒绝时，首处两个槽均未写，次处只写容器。三库各去掉三次根复制中的一次，九个反例均被拒绝。

〔逐位〕仅比较合成树上的有效字段。根 6 找到容器 8，`+0x58` 是三字 `1,8,1008`。窗口 1 找到开关 3，`+0x70` 是四字 `1,3,1003,0`。空值只检查标签。没有发起交易、请求广告或播放音频。

〔观测〕旧版 `7d5eee14` 普通、录制及 §381 四种绑定的六份对照库均缺音频父节点复制和八处同型转换。对照模式分别核对 12 组交接、9 组容器事件以及两组拒绝条件失效的现象。复跑时用 `--previous` 逐份追加旧库。§383 的前半段工具只接受 `cfd0eab2` 作为旧样本，ARM64 只接受 `caa44560`。

```bash
"$P" -B re/tools/ready_copies.py --check --negative --player "$N" --player "$V"
"$P" -B re/tools/ready_holder.py --check --negative --player "$N" --player "$V"
```

## 385. 录制库的固定节点名与普通库的文件读取

〔观测〕§383 两种玩家构建改变了内联决策。以下地址只属于这两份库。复用 §382 的[节点检查](../tools/node_query_sites.py)和 §381 的[音频路径检查](../tools/audio_resource_paths.py)，均保留独立函数与内联两种判据。

- 录制库 `GraphwarSetupControl` 查找从 `0x489d9c` 到 `0x46e290`，`0x46e327` 转至 `0x46fa90`。递归体先判 20 字节，再于 `0x46fbbc/0x46fbc9` 比较 `0x997e0` 与 `0x9b4c0` 两块常量。第二块有效 4 字节，末 12 字节为零。逐项改前段、尾段、补零、长度或相等跳转，五次均未被接受。两种玩家库各配上 41 组，仍有 §382 所列的两组额外查询。
- 普通库从 `0x4878b0` 进入音频构造。`0x4879fd` 处理参数，`0x487a03` 做线程检查，`0x487a3a` 取 Scene 索引 11077，`0x487a81` 调 `0x4b1970`。核对两个重定位槽、类名、方法名、静态方法索引、空实例和传入的路径。内存中分别改动这七项，均被检出。录制库仍有独立的 `FileAccess::get_file_as_bytes`。
- 〔逐位〕Linux 原版与本轮及 `7d5eee14` 的两种玩家各两份、Android 原版与三份玩家的六个路径逐字节相同。Linux 四份玩家的 WAV 对照均包含五组 PCM 相同、四组表头失败和三组迭代失败。〔观测〕媒体读取在引擎边界替代。文件内容、音量及设备输出不在这组检查范围。

```bash
"$P" -B re/tools/node_query_pair.py --check --cross --player "$V"
"$P" -B re/tools/audio_resource_paths.py --check --cross --player "$N" --player "$V" --android-player "$A"
"$P" -B re/tools/audio_wav_pair.py --check --macos --player "$N" --player "$V"
```

## 386. 广告开关的两种方法调用与可变借用

〔观测〕[开关调用对照](../tools/ad_switch_pair.py)从每份 ELF 的 48 个项目初始化器出发，追踪方法和常量注册。运行方法回调，以合成名称句柄和属性元数据截取 `ClassMethodInfo`。`+0x78` 是 varcall，`+0x80` 是 ptrcall。下表列 2.0.60 原版的包装入口 → 类型派发体。Linux 另用 §96 类表核对。

| 方法与调用方式 | Linux `0x500b60` 注册 | Android `0x4576c4` 注册 |
| --- | --- | --- |
| `are_ads_enabled` ptrcall | `0x4f02b0 → 0x422ab0` | `0x4492c8 → 0x377cf4` |
| `are_ads_enabled` varcall | `0x4f0520 → 0x42b7e0` | `0x449364 → 0x3788d8` |
| `get_ad_unit_id` ptrcall | `0x4f0370 → 0x42e920` | `0x44922c → 0x36f3d0` |
| `get_ad_unit_id` varcall | `0x4f0430 → 0x42e500` | `0x449424 → 0x378c6c` |

〔观测〕每个包装入口各送字段 0、1。沿真实指令检查调用上下文、零参数 varcall、成功借用和释放。可变借用计数都是 0 → 1 → 0，未改对象字段。仅 Android 的布尔方法读 `+0x18`。字符串转换时仍持有借用，返回合成令牌后先解除借用，再把令牌交给返回值转换。

〔逐位〕布尔 ptrcall 的结果字节和 varcall 转成 Variant 前的输入，在 Linux 都为 0、0，在 Android 都为 1、0。ptrcall 另查输出区两侧哨兵。两种字符串路径都核对转换前的 38 字节，各自与同平台原版相同，两平台之间不同。没有对比封装后的 Variant 或引擎分配的字符串。

〔观测〕本轮两份原版、§383 三份玩家库、`d45789c7` 两端、`7d5eee14` 的四份 Linux 绑定试构建和一份 ARM64 旧绑定延迟表试构建，合计 12 份，每份 8 条正常路径。逐一对调调用上下文方法名的预期，再单独改变一字节字符串输入，48 加 12 个反例都被拒绝。未覆盖借用冲突、非零参数、插件、真实账号或 iOS。客户端文档的[方法表](16-client.md#20-graphwar_ad_switchrs-的方法字段与注册)已按两种 ABI 分列。

```bash
# 用 §383 的三份新库加两份原版。旧库可以重复追加同平台选项。
"$P" -B re/tools/ad_switch_pair.py --check --negative --player "$N" --player "$V" --android "$A"
```

## 387. 根节点四个信号的延迟派发

〔观测〕§198.3 最初只看 `is_connected`。在 Linux 2.0.60 和 `e9e9bbac` 的客户端里，这个查询都返回真。检查同一 Callable 的连接项才看出原版的 `flags` 为 1，后者为 0。复原端改在 `GraphwarRootNode::ready` 使用 `ConnectFlags::DEFERRED`。

| 发出信号的对象 | 信号 | 绑定方法 | Linux 调用点 | Android ARM64 调用点 |
| --- | --- | --- | --- | --- |
| SceneTree | `on_request_permissions_result` | `request_permissions_result` | `0x3a44e0` | `0x39b8b4` |
| IAP_holder | `purchase_confirmed` | 同名 | `0x3a4600` | `0x39b97c` |
| IAP_holder | `purchase_pending` | 同名 | `0x3a4630` | `0x39b9ac` |
| IAP_holder | `purchase_denied` | 同名 | `0x3a4660` | `0x39b9dc` |

- 〔观测〕Linux 四处均进入 `0x3a0e20`。`0x3a0eeb` 将 `ecx` 置 1，`0x3a0ef0` 经 GOT `0x9ba730` 调 `0x88f440`。即使为调用者的第五实参寄存器放入 77，内层仍读到 1。复原端普通库在 `0x48cbb6` 等处显式传 1，`0x463700` 的包装器在 `0x4637d1` 调 `0x88b0d0`。
- 〔观测〕Android 四处的 `w4` 都为 1。`0x36dc34` 的包装器在 `0x36dcf4` 从 `w21` 恢复到 `w3`，`0x36dcf8` 调 `0x7d5bb4`。旧库 `c2b299bd` 的 `0x3d6e04` 从零寄存器取值。仅修改句柄和版本标签、仍用默认连接的中间库，Linux 与 Android 的四个内层实参也都为 0。
- 〔观测〕[启动场景](../tools/root_ready_scene.py)逐项核对信号目标和连接标志。缺 IAP_holder 时保留权限连接，另三项没有指向该根节点的连接。Godot 4.7.2 下，带符号的复原调试库与原版在 11 对场景内各有 448 次受监测启动调用，另各捕获 11 次权限回调。回调时序独立计数。
- 〔观测〕在测试场景中手动发出一条虚构的拒绝结果。分别在发出前、发出返回后和等到下一次 `process_frame` 时调用 `log` 作标记。Linux 原版跟踪 `log` 的 varcall `0x3b6340` 与权限方法体 `0x3b4ec0`。原版与修正版均在第二、第三个标记之间收到一次回调。旧调试库在英文默认布局和阿拉伯语缺容器两组中都在第一、第二个标记之间收到回调。该实验没有请求操作系统权限。
- 〔未知〕购买相关信号只验证连接，没有发起交易。未用此实验判定移动端权限弹窗、商店服务和相册的实际交互。

## 388. 基类句柄与版本标签的求值顺序

〔观测〕Linux 原版 `0x3a442f` 检查构造状态，`0x3a443c` 调用 `0x44ad70`，通过绑定表 `+0x460` 取实例标识。四个 Callable 均把 16 字节的基类句柄交给 `0x4362f0`。Android 在 `0x39b834 / 0x39b8cc / 0x39b8f8 / 0x39b924` 调 `0x47f67c`，相应的构造器为 `0x36db18`。旧实现的 `to_gd()` 多出克隆和向用户类转换。此处改为 `self.base().callable(...)`。§383 的八次节点查询仍保留各自的同型转换。

〔观测〕Linux 在 `0x3a46ba` 转换句柄，查找 `VersionLabel` 后于 `0x3a4708` 释放基类可变借用。`0x3a471e` 先检查 Label 接收者，再分配和格式化版本号。`0x3a47f9` 调 `0x3ec130`，后者在 `0x3ec149` 经 GOT `0x9bb160` 调 `0x8c04e0`，参数类型为 `&String`。Android 对应 `0x39ba8c` 检查、`0x39ba9c` 分配、`0x39bb30` 调 `0x42008c`、`0x4200b8` 调 `0x7ce430`。两端在版本字符串释放后按构造逆序释放四个 Callable。

〔逐位〕所测版本字符串均为 `2.0.60` 的六个 UTF-8 字节，长度 6、容量 8。〔观测〕旧普通库 `d5e33fd0` 在 `0x4e80ce` 分配，`0x4e80e5` 才检查接收者，并在外层构造和释放 GString。复原端现在直接将返回的字符串借给 `set_text`。查找失败时原版的 `unwrap` 指向 `src/graphwar_root_node.rs:1402:132`，与依赖库中转换失败的 `gd.rs:449:14` 分开验证。

- 〔观测〕[Linux 对照](../tools/ready_tail.py)分开运行基类句柄辅助函数、四次信号包装器和版本标签尾段，静态核对调用位置与实参。保留普通库 `4ac7f9b2`、录制库 `a0d828d7`、两份仅修句柄和标签的中间库以及九份旧库的分组结果。旧库包括 `e9e9bbac` 的普通、录制和旧绑定惰性表试构建。实际运行时传入与库相符的源码以复核失败位置。
- 〔观测〕[Android 对照](../tools/android_ready_tail.py)从首次准备 Callable 运行到退出或指定失败位置。原版、普通库 `5b076d16`、中间库 `92c1af5a` 和旧库 `c2b299bd` 分别核对容器存在、容器缺席、标签缺失、同型转换拒绝。旧库 `9bbd82dc` 未见此转换，只核对前三种，共 19 例。两端当前库使用 0.5.5，转换拒绝指向 `gd.rs:431:14`。
- 〔观测〕上述模拟使用合成对象、名称、方法和引擎调用边界。Linux 的 5 项和 Android 的 7 项指令破坏均在预期断言处被拒绝，覆盖错误实例标识、标志丢失、接收者检查、版本号和销毁槽。Android 另区分传参和包装器内丢失标志，并缩短信号名。未执行系统回调或验证渲染像素。
- 〔推断〕两种平台的参数形状和执行顺序均支持现有 Rust 写法。编译器可能内联或合并不同表达式，仍不能唯一确定原文。

```bash
# P 为安装了依赖的 Python。N、V 是本轮普通和录制 Linux 库，A 为 ARM64 玩家库。
"$P" -B re/tools/ready_tail.py --check --negative --player "$N" --player "$V"
"$P" -B re/tools/android_ready_tail.py --check --negative --player "$A"
# 旧库可追加 --previous。仅修句柄和标签的对照用 --immediate。Android 旧对照按摘要区分。
# 在仅有环回接口的网络环境中运行，调试版需要符号。两种发布版分别指定 --client 目录和 --ui-only。
"$P" -B re/tools/root_ready_scene.py --check
```

## 389. 特效回调在副本上借用绘制器

〔观测〕每个 `EffectDrawer` 订阅捕获一个 24 字节句柄，前 16 字节是对象和实例标识，最后 8 字节可缓存引擎存储地址。Linux 2.0.60 的两个回调先复制句柄，在栈上借用副本。§296 旧探针替代了完整的 Control 转换，直接在模拟结果里填入存储地址，因而遮住了首次呼叫的差异。[更新后的对照](../tools/effect_base.py)保留转换指令，提供类标识、动态类型测试与引擎存储查询。真实订阅入口的两份捕获的末 8 字节都是 0。

| Linux 回调 | 入口 | `clone` 检查 → `0x406520` | 借用副本 → `0x40a0d0` |
| --- | --- | --- | --- |
| `effect_info_event` | `0x4e2d50` | `0x4e2d82` | `0x4e2db7`，`rsp+0x20` |
| `tick_event` | `0x4e2a30` | `0x4e2a61` | `0x4e2a98`，`rsp+0x30` |

〔观测〕[连续回调](../tools/effect_group_lifetime.py)复用 §332 的事件投递和帧序列。依次交付特效 31、一次 Tick 和特效 32。原版三次都查询存储，`0x40a17f` 将指针写到副本 `+16`。旧普通库 `4ac7f9b2` 在 `0x46d32f` 直接写回各自的捕获，第二次收到特效时少查一次。换成旧绑定的试构建 `789464f1` 在 `0x4c568f` 仍有同样差异。修正后在两个回调中都先复制捕获，再 `bind_mut`。Linux 普通与录制库的结果相同，使用 0.5.5 和 477501f 惰性表的两组构建均已复跑。

- 〔逐位〕在原版和这四份修正库上，逐次比较的粒子数据 28,864 字节、组头 440 字节、提交给画布的参数 17,196 字节相同。旧库在这些输出上也相同。〔观测〕两边各 15 次绘制、14 次处理、一次清场，给定 384 个随机字。依次去掉两处复制检查之一或一次缓存写入，三项反例都在相应的事件序列处被拒绝。
- 〔观测〕[Android ARM64](../tools/android_effect_callbacks.py) 的 `0x43d528 / 0x43d5b8` 分别传递表 `0x853d68 / 0x853d90`，各取 `+32` 的入口 `0x43d748 / 0x43d930`。`0x43d780 / 0x43d970` 调 `0x382ba4` 检查复制，`0x43d7a8 / 0x43d998` 把栈上副本传给 `0x386818`。各连续调用两次，原版 `0x3868c8` 和修正版 `703a6b17` 的 `0x3b1020` 均四次写副本。旧库 `5b076d16` 在 `0x3b1060` 共两次写回捕获。
- 〔观测〕ARM64 检查待处理 ID 31 和 32、没有管理器的 Tick 路径以及借用恢复。破坏操作名长度、实例 ID、副本地址、复制检查、缓存写入五种反例均被拒绝。引擎边界为模拟，未用此项验证完整 Android 粒子步进。
- 〔推断〕复制后借用可以写成 `handle.clone().bind_mut()`。原变量名未知。订阅捕获的缓存生命周期可由上述实测区分。

```bash
# N、V、A 分别为本轮普通、录制和 Android 玩家库。effect_base 的 --previous 专指旧样本 239e0606。
"$P" -B re/tools/effect_base.py --check --player "$N"
"$P" -B re/tools/effect_group_lifetime.py --check --negative --player "$N"
"$P" -B re/tools/effect_group_lifetime.py --check --player "$V"
"$P" -B re/tools/android_effect_callbacks.py --check --negative --player "$A"
```

## 390. 实体重绘订阅与重复回调

〔观测〕[实体订阅对照](../tools/entity_ready_callbacks.py)检查 §76 中六个名称和各自的虚表。Linux 原版在可重复入口 `0x4b4990` 先于 `0x4b49bc` 调 `0x407030` 检查 `clone`。`0x4b49c1..0x4b49cf` 把 24 字节捕获复制到 `rsp+0x20`，`0x4b49f1` 用副本调 `0x409a10`，`0x4b4a13` 置脏。消费入口 `0x4d8b00` 也检查复制。原版冷缓存写入点 `0x409abf` 指向副本。旧库 `4ac7f9b2` 在 `0x46d43f` 写回捕获，修正后与原版一样只修改副本。

〔逐位〕六个事件分别取空缓存、有缓存两种输入。可重复入口连调两次，消费入口只调用一次。每份库 36 次，合成的 `0x110` 字节对象里仅 `+0x108` 从 0 变 1，48 字节借用状态恢复。〔观测〕空缓存时原版及四份修正库每次都查存储，有缓存时均不查，捕获内容不变。对照的四份旧库则在重复调用时保留此前写入的指针。删除两个入口任一处复制检查、去掉写入、改变置脏值四个反例均被拒绝。

〔观测〕使用 Godot 4.7.2 调试库与 Linux 原版对照。实体 `process` 4 次、6 个位置、384 项观测一致。待机环在同时与顺序模式各 3 次绘制、5 个位置，分别核对 174 与 159 项。另核特效的 5 个多边形和 30 个坐标字。自然计时的一轮重绘数为 89 和 90，两边均有 144 次粒子步进。按 §296 对回放第 65 帧分别调整 −1、0、+1 tick，三组各 89 个客户端帧的受测事件完全相同。未据此认定自然计时的每一帧均相同。

```bash
"$P" -B re/tools/entity_ready_callbacks.py --check --negative --player "$N" --player "$V"
# 以下使用带符号的调试库及本机原版，在仅有环回接口的环境运行。
for name in entity_process_scene entity_ring_scene effect_scene effect_process_scene; do
    "$P" -B "re/tools/$name.py" --check
done
for shift in -1 0 1; do
    "$P" -B re/tools/effect_process_scene.py --check --clock "$shift"
done
```

## 391. 普通按钮与长按动画的基类句柄

〔观测〕[按钮初始化](../tools/button_ready.py)从 Linux 2.0.60 `0x4e3f20` 开始执行。`0x4e3f40/0x4e3fb9/0x4e4032/0x4e40ab` 四次调 `0x44b0b0`。每次都在 `0x44b0db` 通过绑定表 `+0x460` 取实例 ID，返回两个字的基类弱句柄。依次给四个不同 ID，前三个到达 `pressed`、`button_up`、`button_down` 的 Callable 构造，第四个传给 `get_parent`。有父节点才查 `AnimationRect`，正常退出逆序释放三个 Callable。

〔观测〕三个信号各自取可变基类借用。`0x4e3f9f/0x4e4018/0x4e4091` 调 `0x3a0fb0`，在 `0x3a107e` 经 GOT `0x9ba730` 到 `0x88f440` 时标志均为 0。让连接返回 31，仍走跟踪、释放与后续连接。这里沿用普通连接。§387 的权限与商店信号走另一包装器。

〔观测〕[长按绘制](../tools/long_press_handles.py)从 `0x4d8100` 执行，三次调 `0x44ac60` 取 Control 弱句柄。前两次在 `0x4d8168/0x4d820c` 分别取父节点并转 Control，各读位置、尺寸。读完窗口尺寸后第三次取自身全局位置。两次父查询各有缺父和转型失败出口，位置分别为 `52:55/52:86` 与 `53:56/53:87`。

〔逐位〕长按的 26 组输入逐条核对停止状态、失败位置和弧参数。〔观测〕两处控制器改用 `base()` 后，普通与录像库两种绑定配置的句柄、调用和清理顺序均与原版相符。四份修改前的库也有相同的长按失败位置，但两控制器都额外克隆并转换到用户类。按钮和长按分别拒绝 8 和 4 个客体内存反例。引擎调用、屏幕查询和时钟有模拟边界，未执行异常展开。

以下各节 `P` 为具备仓库分析依赖的 Python，`N` 与 `V` 为保留符号的普通和录像玩家库。`OLD` 取本轮修改前的 `c2173edc` 普通库。

```bash
for t in button_ready long_press_handles; do
    "$P" -B "re/tools/$t.py" --check --negative --player "$N" --player "$V" --previous "$OLD"
done
```

## 392. 实体绘制的根节点查询和订阅边界

〔观测〕[实体入口](../tools/entity_root.py)执行 Linux 原版与两种绑定下共四份新玩家库。用合成根节点和无客户端的后端，分别核查正常、查找失败、后端借用冲突，订阅时还在第二到第六个捕获点分别注入冲突。下表调用点和行列均取原版。

| 入口 | 取基类 | 查找根节点 | 释放可变借用 | 绑定根节点 | 缺根出口 |
|---|---|---|---|---|---|
| `ready` | `0x4b41d5` 取弱句柄 | `0x4b424c` | 无 | `0x4b427e` | `532:129` |
| `process` | `0x4b4bf5` 可变 | `0x4b4c63` | `0x4b4c94` | `0x4b4ca1` | `587:133` |
| `draw` | `0x4b28ac` 可变 | `0x4b291f` | `0x4b2954` | `0x4b2961` | `606:133` |

〔观测〕`ready` 为六个事件分别取得抽屉句柄，然后各自独占后端、订阅、归还。冲突位置依次为第 536、544、552、560、568、576 行的第 26 列。四份旧库只有一次独占，构造六个捕获时借用值均为 −1，三个入口缺根时共用一个失败点。修正后六次构造都在独占之前，冲突点间距和列号吻合。三处找根各有独立的失败位置，绝对行列与原版仍有差异。开发库保留离树诊断，运行时缺根出口以玩家库为准。

〔观测〕普通库 `48a9826f` 的 `to_gd` 在 `0x4aa3ba` 内联转换检查，`0x4aa3d4` 查动态类型，成功时清空第三字。探针让指令实际写入空缓存，后续从模拟的绑定表 `+0x428` 查存储。只有创建借用时需要该查询。引擎类型服务、节点查询、订阅终端为替身，冲突路径停在 panic 入口。

```bash
"$P" -B re/tools/entity_root.py --check --negative --player "$N" --player "$V" --previous "$OLD"
"$P" -B re/tools/entity_ready_callbacks.py --check --negative --player "$N" --player "$V"
```

## 393. 实体重绘在同一借用内读取视图并计算变换

〔观测〕Linux 原版 `draw` 在 §392 的第一次可变借用结束后，取出客户端与该帧数据。`0x4b29df` 再次借用基类，`0x4b2a09` 从借用中的 `+24` 取得视图句柄，`0x4b2a3d` 读尺寸，`0x4b2a5a` 查队伍，`0x4b2af8` 算变换，`0x4b2b03` 归还。原复原端在取得第二次借用前就读了尺寸。现在按原顺序取值，离树场景的辅助入口放在研究区。

〔逐位〕[待机环实参](../tools/ring_draw_lifetime.py)按模式各取 26 个场景，各走两种时钟。同步回合 52 次绘制含 306 段弧、216 个箭头，顺序回合 52 次含 150 段弧、90 个箭头。四份新 Linux 库与原版按实体核对绘制参数一致。〔观测〕原版三个角的 `sincos` 传参顺序为 `(1,2,0)`，候选出现 `(0,2,1)` 和 `(2,1,0)`。只核对这些入参位型与送绘结果，未要求不同实体遍历次序或编译器指令调度一致。六份此前的库能区分出先读尺寸的路径。

〔观测〕用 Godot 4.7.2 重跑 §390 的四组场景。实体处理有 384 个观测值，实体环两组分别 174、159 个，特效覆盖五个多边形的 30 个坐标。特效自然时钟下两端各重绘 89 次，处理步数分别为 147 和 146。固定相对时钟为 −1、0、1 后各有 89 对重绘帧一致。以上不外推到整局像素或任意帧率。

```bash
"$P" -B re/tools/ring_draw_lifetime.py --check --negative --player "$N" --before-view "$OLD"
for t in ring_room_opening ring_replay_cadence; do
    "$P" -B "re/tools/$t.py" --check --player "$N"
done
```

## 394. Android 实体绘制的订阅点和基类借用

〔观测〕[ARM64 静态核查](../tools/android_entity_sites.py)从 2.0.60 的 `ready/process/draw` 出发。`0x4bac48/0x4bb5f4/0x4b94d8` 都调 `0x3a238c`。三个缺根、六个订阅借用冲突和两个逐帧借用冲突的原版位置，均与 Linux 对应位置相同。首个订阅调用在 `0x4bad40`，其后每隔 `0xb0` 还有一次，共六次到 `0x406e80`。虚表从 `0x85a9f0` 起，间距 `0x28`，共享析构 `0x4d6860`、大小 24、对齐 8、一次回调 `0x4d5948` 和可重复回调 `0x4bb378`。六张表不能据此合并为一个事件。

〔观测〕[绘制视图](../tools/android_entity_view.py)第一段借用 `0x4b9470..0x4b94fc` 包住根查询，随后 `0x4b9504` 绑定、`0x4b952c` 归还根节点。第二段 `0x4b956c..0x4b965c` 包住 `0x4b9590` 的句柄复制、`0x4b95d8` 的尺寸、`0x4b95ec` 的队伍与 `0x4b9654` 的变换。两份 ARM64 玩家库均见同样顺序。

| 玩家库 SHA-256 前缀 | API | 首段借用 | 次段借用 |
|---|---:|---|---|
| `ea41b534` | 24 | `0x3ef74c..0x3ef7d8` | `0x3ef844..0x3ef938` |
| `f5a910f7` | 29 | `0x4a5488..0x4a5510` | `0x4a557c..0x4a566c` |

〔观测〕两工具在普通和优化 Python 下输出相同，另核三份旧库 `703a6b17/2b80b634/9bbd82dc`。互换新旧参数都被拒绝。静态检查覆盖调用、重定位和寄存器关系，不计作手机渲染帧。`A` 为带符号的 ARM64 玩家库，`O` 为修改前的 ARM64 库。

```bash
"$P" -B re/tools/android_entity_sites.py --check --negative --trace --player "$A" --previous "$O"
"$P" -B re/tools/android_entity_view.py --check --negative --player "$A" --previous "$O"
```

## 395. 连接号在分配前没有有效载荷

〔观测〕Linux 原版收到 `ConnectedToServer` 时在 `0x45995f` 读编号，`0x459962/0x459968` 写入连接处理器的标签和编号。断开时在 `0x4592eb` 检查标签为 1，只有匹配才在 `0x4592f4` 读取 `+4`。构造后暂时不送首包，原版、默认绑定玩家库与 `477501f` 懒加载玩家库的标签均为 0，后四字节分别读到 0、0、1。在首帧前给这四个字节填两种不同的值，空帧处理后仍保留。没有证据表明发生了额外取号。

〔观测〕[进房对照](../tools/ring_join_timing.py)与[结算对照](../tools/result_authority_player.py)现在共用 [连接号读取](../tools/client_connection_oracle.py)。标签为 0 时只比较缺省状态，为 1 时比较完整编号，其他标签报错。原版处理器实收编号 0 后与未分配不同，候选改为 1 时比较失败，标签 2 也被拒绝。旧版归档在标签 0 时把载荷统一记作整数 0，保留这一输出约定。四份 Linux 库各跑十个房间。另在回放重绘路径各核 544 次派发、43 次绘制、249 段弧和 57 个箭头。

〔观测〕[添加机器人](../tools/add_bot_oracle.py)的两个接收者不能共用偏移。连接处理器在 `0x5169d7/0x5169db` 查 `Rc+24`，`0x5169eb` 读 `Rc+28`。本地玩家管理器在 `0x51a58c/0x51a593` 写本体 `+24/+28`，`0x519f68/0x519f71` 按同一布局读。计入引用计数与借用头后，后者的标签应写 `Rc+48`，原测试误写在数组头。修正后 Linux 32 个要求有本地连接的用例全部确实设上了标签。〔逐位〕Linux、Android、四版双架构 Mac 各 64 组请求结果仍与归档公共字段一致。此处只改了测试输入和比较逻辑。

〔观测〕顺带复核 §327 的握手与[玩家行](../tools/setup_row_handles.py)。部分绑定将 `from_variant` 内联进数组迭代，探针现在同时识别返回区的 `RawGd` 与独立转换，核对取元素、接收者和引用计数。原来在 `RankIcon` 处中断的访问发生在模拟器里。四份本轮库及四种绑定样本各核对了 19 帧收包顺序和 72 组行操作，未出现调用序列差异。网络和引擎接口均由探针提供。

```bash
for t in connection_option local_player_oracle add_bot_oracle setup_request_oracle client_connection_oracle client_wait_oracle; do
    "$P" -B "re/tools/$t.py" --check
done
"$P" -B re/tools/ring_join_timing.py --check --negative --player "$N"
"$P" -B re/tools/result_authority_player.py --check --player "$N"
for t in setup_receive_order setup_row_handles; do
    "$P" -B "re/tools/$t.py" --check --player "$N"
done
```

## 396. ARM64 的跨片段寄存器与内联场景加载

〔观测〕[外观界面](../tools/android_grid.py)在 `ea41b534` 的 `0x39a250` 就从栈上取布尔值到 `w27`。`0x39a4ec` 调用 `load_items`，恢复两处借用后 `0x39a508` 仍测试该值。另一路在 `0x435e14` 内联加载场景，`0x435e3c` 构造参数，`0x435e5c` 调加载实现，`0x435e98` 释放，`0x435eb8` 实例化。原探针只认调用后重读栈的形式和独立加载包装器。

〔观测〕[根节点尾段](../tools/android_ready_tail.py)从 `0x39a79c` 附近开始执行会遗漏保存在 `x28` 中的绑定表地址。补查 `0x39a228..0x39a230` 的取址，校验 `0xa375f0 → 0xa3a070` 的重定位，并检查片段之间没有覆盖该寄存器，再恢复入口状态。两个脚本的改动都没有改变客户程序。

〔观测〕商店 14 组输入中，八份预加载库除 §379–380 的引用检查次数外均吻合，旧负例 `7e141799` 有 13 组其他差异。`477501f` 懒加载库 `9bbd82dc` 的 14 组调用记录连同引用检查次数均相同。原版与七份候选的根节点尾段另经普通及优化 Python 复跑，含立即派发和错误槽位的反例。`G` 为 `9bbd82dc` 对应的带符号库。

```bash
"$P" -B re/tools/android_grid.py --check --player "$A" --old-lazy "$G"
"$P" -B re/tools/android_ready_tail.py --check --negative --player "$A"
```

## 397. 启动录像时的两条取图语句

〔观测〕[Linux 事件注入](../tools/video_view_failures.py)和 [ARM64 静态核查](../tools/android_video_views.py)在原版 2.0.60 均找到两组三个 `unwrap`。下表每格按视口、纹理、图像顺序排列。两条源码行的失败列号都是 60、83、104。

| 命令 | 原版行 | Linux 位置记录 | Android 位置记录 |
|---|---:|---|---|
| `save_clip` | 573 | `0x951be8/0x951c00/0x951c18` | `0x84b2f8/0x84b310/0x84b328` |
| `save_summary` | 537 | `0x951cd8/0x951cf0/0x951d08` | `0x84b3e8/0x84b400/0x84b418` |

〔观测〕修改前两条路径都停在复原端 1300、1302、1304 行的第 18 列。改为各自在一行内经视口、纹理取图，分别落在 1488、1483 行，列号与原版一致。三项扰动分别检查两路径次序、分行和列号。新旧两种绑定各复跑 24 种缺键、9 个空值停止点。没有改变 §351 中找不到播放页时的返回。无显示驱动或未启用编码器时的提示仍是工程差异。

〔观测〕[写入器构造前](../tools/video_start_size.py)只对图像做一次 `upcast_ref` 和一次 `Image::get_size`。Linux 调用经 `0x9baa58 → 0x8b6fb0`，方法哈希为 `0xdbffeaf0`。下列各组是两端原版的调用点。

| 命令与平台 | 释放纹理 | 取尺寸 | 构造写入器 |
|---|---|---|---|
| Linux 片段 | `0x3b1aee` | `0x3b1b0e` | `0x3b1b20` |
| Linux 摘要 | `0x3b3bd3` | `0x3b3bf3` | `0x3b3c08` |
| Android 片段 | `0x3a7bf0` | `0x3a7c0c` | `0x3a7c1c` |
| Android 摘要 | `0x3a9be8` | `0x3a9c04` | `0x3a9c14` |

〔逐位〕Linux 采用 1280×720、703×1091 以及高 16 位非零的合成向量，分别改变命令、权限和先前是否已有写入器。每份库 18 组核对写入器收到的完整宽、高和摘要标志。旧库分别取宽和高，新库一次取回向量。六个反例涉及宽高、标志、类型、释放、接收者和方法哈希。此处停在写入器入口。Android 玩家库未启用录像，原版检查拒绝了 19 个内存变异，不能据此报告 Android 对照成功。

本节至 §399 中 `V` 为带符号的录像玩家库，`N` 为无编码器的普通玩家库，`E` 为 `ac0d308f` 的录像玩家库。

```bash
"$P" -B re/tools/android_video_views.py --check --negative
"$P" -B re/tools/video_view_failures.py --check --negative --player "$V" --shared "$E"
"$P" -B re/tools/video_start_size.py --check --negative --player "$V" --previous "$E"
```

## 398. 导出时屏幕接收者和图像的生存期

〔观测〕[查表与重绘](../tools/video_screen_lookup.py)对每个场景执行两次。一次固定表，另一次在写入器构造时切换到内容相同、地址不同的表，旧表保留。核对真实查找次数和重绘接收者，避免只比传入的对象 ID。

- `save_clip` 在 `0x3b1a0c` 找到 `PlayScreen`。有回放面板时先禁用按钮，`0x3b1bac` 重绘沿用第一次返回的地址。ARM64 在 `0x3a7b34` 查找后用 `x20` 保留到 `0x3a7c90`。
- `save_summary` 在 `0x3b3af1` 查找。回到首个检查点、清理平面并处理按钮后，`0x3b3d17` 重新查找，`0x3b3d3b` 使用第二个地址。ARM64 对应两个查找点 `0x3a9b2c/0x3a9cf8`。
- 修改前两条路径都查两次。现在片段路径把屏幕借用保留到重绘。两份新库各 9 组的两次执行均符合原版，两个错地址及一个省略查找的反例被拒绝。换表是区分取值来源的实验，实际游戏是否更换这张表仍未知。

〔观测〕[图像释放](../tools/video_image_lifetime.py)中，原版 Linux 在目标选择与清理之后才在 `0x3b4350` 释放图像。成功时不能在 `0x3b4346` 归还借用前释放，摘要清理还核对 `0x3b409b`。Android 在 `0x3aa00c` 写回借用，`0x3aa010 → 0x39832c` 释放图像，断线路径从 `0x3a7d44` 进入同一收尾段。图像此前在复原端写入器刚建好时就被释放，现由按钮分支持有到末尾。

〔观测〕[目标选择](../tools/video_target_order.py)和[断线对照](../tools/replay_clip_disconnect.py)执行真实的录像启动代码，模拟 Godot 接口、时钟和编码器。9 组目标选择中，旧库均提前归还图像，新库均与原版事件和终态相符。重放 §289 的断线与内存改为 `EndingGame` 的分支，销毁写入器和恢复按钮时的时钟与后端借用状态相符。均未在真实录像中注入断网。

```bash
for t in video_image_lifetime video_screen_lookup; do
    "$P" -B "re/tools/$t.py" --check --negative --player "$V" --previous "$E"
done
"$P" -B re/tools/video_target_order.py --check --player "$V"
"$P" -B re/tools/replay_clip_disconnect.py --check --player "$N" --video "$V" --early-video "$E"
```

## 399. 保存结束与退出时的两次静音写入

〔观测〕§289 的早期探针只拦截静音辅助方法，会漏掉内联写入。现在在 [运行场景](../tools/replay_clip_exit_scene.py)里直接观察 `AudioServer::set_bus_mute`。原版经 GOT `0x9ba9a8 → 0x89d7a0`，表中地址为返回地址。每次同时读总线编号、写入值、手动静音位与临时静音位。测试从空白用户目录开始，主总线为 0，手动静音位始终为 0。

| 案例 | 临时静音置 1 | 正常完成置 0 | 退出置 0 | 核查范围 |
|---|---:|---:|---:|---|
| 此前未保存 | 13 | 14 | 16 | 第 0–18 帧 |
| 曾保存一个片段 | 9、55 | 50 | 58 | 第 0–60 帧 |

〔观测〕原版开始和退出时的写入均返回 `0x4bf07b`。正常完成时返回 `0x3a7ebd`。在第一行，第 16 帧虽已解除静音仍有一次主总线写入。第二行第 50 帧属于第一次导出的结束，第 55 帧开始的第二次保存直到退出都未完成。上述两种绑定的录像库逐帧写入、回放操作、按钮、目标刻和写入器存活情况均相同。观察截止退出后第二帧，未录制扬声器输出。

〔观测〕复原端 `on_start_video` 返回的图像占用一个标签和两个数据字，接收者相应移到 `rsi`。`983b10f9` 在 `0x48bf7f/0x48bf84` 一次搬运两字，`5711e951` 在 `0x49275b/0x492764` 分开写入。探针校验返回区后再识别写入器地址。两份当前库、两份此前返回布尔值的库和一份中间库均能定位。另有三组离线检查覆盖漏写、重复写、相邻位、接收者与部分图像写入等反例。

〔观测〕另跑常规回放导出，两端解码得到以下帧数。开发库单测 768×464 的 6 次按键、33 个观测值。普通无编码器库只保存截图。没有做 MP4 字节一致性判定。

| 尺寸 | 第一段 H.264 | 第二段 H.264 | PNG |
|---|---:|---:|---:|
| 768×464 | 4 | 89 | 1 |
| 640×480 | 4 | 90 | 1 |
| 960×640 | 3 | 89 | 1 |

沿用 §289 的独立回环网与临时内存盘运行 `replay_clip_exit_scene.py --check`。下列 `VIDEO_CLIENT`、`DEBUG_CLIENT`、`PLAIN_CLIENT` 是已导入相同自备素材的三个 Godot 客户端目录。场景测试需要原版、回放、Godot、Xvfb、Frida 和媒体工具。

```bash
python3 -B re/tools/test_replay_clip_exit_scene.py
"$P" -B re/tools/replay_clip_exit_scene.py --symbols-only --client "$VIDEO_CLIENT"
"$P" -B re/tools/replay_export_scene.py --check --client "$VIDEO_CLIENT" --check-sizes
"$P" -B re/tools/replay_export_scene.py --check --client "$DEBUG_CLIENT" --trace-debug
"$P" -B re/tools/replay_export_scene.py --check --client "$PLAIN_CLIENT" --no-video
```

## 400. 分开识别绑定来源与优化后的调用边界

〔观测〕这组 Linux x86-64 实验使用 Rust 1.99.1。以 `a4480e3c` 的录制路径为基准，比较 0.5.5 预载的普通库、录像库（SHA-256 前缀 `6693e36a`、`983b10f9`）与切换绑定及录制器 API 名称的 477501f 延迟组（`910f7f00`、`5711e951`）。这些是复原库的地址。原版调用点见 §362–363、§383–388。对照另包括 `ac0d308f` 这一代的四份库及 `7d5eee14` 的四种加载组合。

- 〔观测〕[绑定布局](../tools/gdext_layout.py)从 ELF 识别类表的大小、GOT 和初始化写入。转换失败的 `gd.rs` 路径另指向 0.5.5 的 431 行或历史绑定的 449 行。路径中仅留下 `/gdext/` 的实验库还需核对构建输入，不能由方法表的大小断定提交。
- 〔观测〕在 `6693e36a` 的 `ready`（`0x44a410`）中，`0x44b2bb` 附近已经进入内联建表。`5711e951` 相应位置为 `0x48a658`。前者的回放处理另在 `0x44d171` 保存根到 `rsp+0x58`。后者 `ready` 的根从 `0x4897b8` 经 `rbx` 和 `0x4897f6` 的 `rsp+0x50` 交给后续调用。栈槽偏移都只属于该次构建。
- 〔观测〕[交接检查](../tools/ready_copies.py)先查寄存器、栈上接收者与返回位置，跳过其他控制器内部工作。[加载检查](../tools/grid_item_lookups.py)和[回调检查](../tools/grid_callback_order.py)单独进入内联段，检查三个 VBox、控件缺失、按钮注册与释放。十二份库里三份没有独立 `load_items` 调用。此时不能据调用者反推独立函数的返回约定。
- 〔观测〕`983b10f9` 把配置构造并入节点初始化。默认值、文件读取和关闭分别见 `0x48284d`、`0x48286c`、`0x482f4d`。`0x483296` 与 `0x4832f2` 复制 176 和 200 字节，随后 `0x483308` 取得启动参数。[档案检查](../tools/player_config_lifetime.py)跟踪这条实际路径。部分类引用检查会内联，[引用检查](../tools/refcounted_checks.py)执行 `check_rtti` 并核对引擎调用的参数，不测引擎内部存活判定。

[分组构建](../tools/gdext_probe_build.py)默认固定在 `7d5eee14`，可显式传 `--revision`。在导出的临时副本内先校验并统一两份绑定锁的格式，再分别选择 registry 或历史路径源。`old-lazy` 等四个名称沿用 §378 实验命名，不随默认依赖变化。此处的路径构建不代替正式入口验收。

```bash
# P 是项目 venv 中的 Python，L 和 V 为同代未 strip 的普通与录像库。
"$P" -B re/tools/test_gdext_probe.py
"$P" -B re/tools/test_gdext_registration.py
"$P" -B re/tools/gdext_layout.py --arch x86_64 "$L" "$V"
for probe in ready_first ready_copies ready_holder ready_tail; do
  "$P" -B "re/tools/$probe.py" --check --negative --player "$L" --player "$V"
done
for lib in "$L" "$V"; do
  "$P" -B re/tools/module_registration.py --player "$lib"
  "$P" -B re/tools/player_config_lifetime.py --check --player "$lib"
  "$P" -B re/tools/replay_row_lifetime.py --check --player "$lib"
done
```

## 401. 待机环绘制期间的可变借用

〔观测〕§393 检查绘制时对视图的借用。本节单独核实复原端的 `InaccessibleGuard`。旧探针给了三个假值，还假定每次释放都单独调用析构函数。在 `983b10f9` 录像库的箭头路径上，`0x4fc05a` 调用 `0x4f0fa0` 创建借用，释放却被内联。`0x4fc1f7..0x4fc20a` 比较借用深度，旧桩的值会经 `0x4fc8e8` 走向 `unwrap_failed`。没有观察到真实游戏因此触发 panic。

〔观测〕[绘制探针](../tools/ring_draw_lifetime.py)用已持有可变借用的状态进入。访问器由宿主代替时同时提供对应的 guard 和状态，访问器被内联时执行库内构造。释放一律由客体完成。检查深度、指针、计数和不可访问标志，离开时比对全部 48 字节。录像库在 `0x4fc226` 调用 `unset_inaccessible`，`0x4fc245` 还原指针，`0x4fc249` 写回深度。

〔观测〕[回放检查](../tools/ring_replay_cadence.py)的检查点跳转会在一次模拟调用内重放多条事件。并行时一次未返回到哨兵，另两轮重跑同一入口 `0x498240` 分别耗时约 24.8、24.0 秒并正常返回。〔推断〕这与原 30 秒上限有关，首次失败没有保留超时标记。两侧只给前后跳转 90 秒，其余调用时限不变，未返回仍失败。运行时间是探针墙钟时间，与游戏帧数无关。

〔观测〕§400 的两份普通库和两份录像库分别独立复跑。每份都和 Linux 原版核对了 43 次绘制、249 条圆弧、57 个箭头和 544 次回放派发，含初次载入和三次回退。样本使用冻结回放片段和模拟时钟，未测 GPU 呈现时间。

```bash
for lib in "$L" "$V"; do
  "$P" -B re/tools/ring_draw_lifetime.py --check --negative --player "$lib"
  "$P" -B re/tools/ring_join_timing.py --check --negative --player "$lib"
  "$P" -B re/tools/ring_room_opening.py --check --player "$lib"
  "$P" -B re/tools/ring_replay_cadence.py --check --player "$lib"
done
```

## 402. ARM64 在初始化中成对取回节点和构造 Callable

〔观测〕原版 Android 2.0.60 的 SHA-256 前缀为 `8a612e95`。复原版 `7e7d5588` 用 0.5.5 预载，`f5a910f7` 是按 `ac0d308f` 这一代源码切换到 477501f 延迟的实验库。以下地址按各自映像解释。

- [转换和输入借用](../tools/android_ready.py)在 `f5a910f7` 的 `0x418810` 看到 `stp x20, x19, [sp, #0x90]`，随后六次转换从同一槽成对装入 `x0, x1`，包括 `0x418a7c`。根对象另存于 `sp+0xc0`，输入控件写入和后端访问会分别读取。探针保留对栈写入来源和转换次数的检查。
- [内联按钮加载](../tools/android_grid.py)在此库从 `0x41914c` 追踪根、句柄与纹理加载器，在 `0x419224` 进入内联部分。三处 VBox 的失败路径共享一个 `unwrap_failed`，另外五处单独检查。四份延迟加载实验库每份 14 例均与原版对齐，另跑 [7 组扰动](../tools/android_player_controls.py)。旧对照 `7e141799` 的 14 例中有 13 例在扣除额外引用检查后仍不同。
- [末段信号连接](../tools/android_ready_tail.py)进入实际的 `Callable::from_object_method`。原版 `0x39b850 → 0x36db18` 与 `7e7d5588` 的 `0x39aa9c → 0x4114d8` 从 `x8` 收返回槽。`f5a910f7` 在 `0x419cd0 → 0x4072c4` 改用 `x0`，节点、方法名和长度各顺移一位。原先观察到的长度 671598 实为指针 `0xa3f6e`。两种形式都在引擎构造入口查两个参数指针和目标槽。缩短方法名和改坏参数指针的负对照均被拒绝。

〔未知〕这些离线片段没有执行系统商店、账户或权限回调，未测真机。`--source` 应指向构建该库时的根节点文件，错配行号必须报错。

```bash
# A 为 0.5.5 预载的 ARM64 库，X 为 477501f 实验库，XS 为后者的根节点源码。
"$P" -B re/tools/android_ready.py --check --negative --player "$A"
"$P" -B re/tools/android_ready.py --check --player "$X" --source "$XS"
"$P" -B re/tools/android_ready_tail.py --check --negative --player "$A"
"$P" -B re/tools/android_ready_tail.py --check --player "$X" --source "$XS"
"$P" -B re/tools/android_grid.py --check --player "$A" --old-lazy "$X"
"$P" -B re/tools/android_player_controls.py --player "$A" --old-lazy "$X"
```

## 403. 主线程建表按实际加载的库核对

〔观测〕[场景探针](../tools/hashmap_order_scene.py)原先在 `--strict-main --check` 下固定接受 27 或 28 次。用 `p5_client_screens` 重现时，原版和两份 Linux 玩家库的业务计数都是 212，去除轮询三元组后都是 140。`6693e36a` 的引擎计数 27 通过，`910f7f00` 的 32 被旧检查拒绝。后者与原版同为 32。仅凭总数无法分辨这 32 次是否出自同一组调用。

〔观测〕严格模式读取场景快照内的玩家 ELF。先以 §400 的路径和布局选组，再校验主线程在 `pre_dlopen` 的每处调用、展开序号、增量和诊断计数。只允许指定方法表入口合并两次增量。原版固定 32，0.5.5 预载固定 27，历史绑定延迟组固定 32。检查完整台账的内部建表总数，以免前缀正确却又多出一次建表。两种交叉组合仍由 §378 的分组实验单独检查。

〔观测〕在 `p5_client_screens` 重跑六组。按 0.5.5 预载、延迟和 477501f 预载、延迟排列，`7d5eee14` 这代库的计数各为 27、33、26、32。`6693e36a` 和 `910f7f00` 分别为 27 和 32。193 次业务操作按序比较，另 19 次重新订阅比较多重集。延迟组 `910f7f00` 虽和原版同为 32 次，这次仍有 17 个重新订阅位置变动。

〔观测〕两个版本各跑 11 场，含第 3 档机器人搜索、战役切换和双进程。每场的业务、服务端和搜索对照都通过。双进程的房主和远端单独检查，各有 174 次非轮询业务建表，诊断计数为零。[归档](../fixtures/hashmap_order_truth.jsonl)仍为 0.5.5 预载时的 11 条。用延迟组导出时须另传 `--out`，不可替换这份历史归档。检验会拒绝漏掉远端、调换两侧标签或把双进程改写成一条同名普通记录。

〔未知〕此处按既定规则比较 19 项重新订阅的多重集与可变轮询次数，不能推出真实墙钟下的线程交错或任意一局的迭代顺序。此次 `p1_mid` 没有再现 C-30，未据此关闭 C-30 或 C-31。

```bash
# C 与 X 是两份已导入的 Linux 客户端目录。隔离本机网络并启用回环。
"$P" -B -m unittest discover -s re/tools -p 'test_hashmap*.py'
for client in "$C" "$X"; do
  "$P" -B re/tools/hashmap_order_scene.py --client "$client" --strict-main --check --all --p1-tail
done
```

## 404. 事件队列写入和回放调用者

〔观测〕沿用 §400 的两份 Linux 普通玩家库。原版在 `0x3d34ae` 克隆整条事件。`910f7f00` 在 `0x48e5f0` 已内联枚举分派，只对名字字段调用 `String::clone`。[暂存转移](../tools/event_pump_pair.py)跟踪实际执行的克隆点，核对名字之前的标签 60、暂存位置、释放和最终队列顺序。

- 〔观测〕原版 Linux 的两个 `tick` 调用点为 `0x451bd3` 和 `0x518297`，Android 另有回放 `0x3d8fb4`。`910f7f00` 也有三个，回放的 `0x4d80f7` 随后内联出队。在 `dispatch` 入口核对整条 72 字节事件、队首、长度和已释放的独占借用。[调用者检查](../tools/tick_return.py)在每份映像覆盖七条正常路径和两处异常入口。〔推断〕未看到这些调用者使用返回值，不能确定 Rust 签名。
- 〔观测〕键 4 的投票后离房样本，第五个 tick 原版在 `0x3d35b5` 三次写队长。`910f7f00` 后两次在士兵移除处理器内的 `0x497944` 写长度，到 `0x49799e` 才归还借用。只监听独立入队入口会漏掉两条移除通知。[移除](../tools/soldier_removal_entry.py)分清主队和暂存槽，[队伍暂缺](../tools/turn_missing_team.py)在归还时核对标签和队伍缺口。
- 〔逐位〕每份映像各 12 个投票房间，比较 64 tick 的 1,802 条事件、197,439 字节。缺口内标签 13、25、14 分别记录 24、10、10 次。[选项](../tools/setup_options_pair.py)另以两个加入次序比较每次九个 tick 的下行载荷。选项中的模拟纹理令牌必须在查名表登记。

## 405. 控件失败位置与绘制入口

〔观测〕[节点查询](../tools/node_query_inlined.py)从第一处列表查询前的纹理加载器保存指令，核对失败分支取回的寄存器和栈位置。`5711e951` 从 `rsp+0x58` 恢复 `r12`，`6693e36a` 从 `rsp+0x78` 恢复 `r13`。前者三处失败均到 `0x48c0d8`，后者均到 `0x44caaf`。分别追踪皮肤、脸和帽子三处的源码行列。另在这两份及 `ac0d308f` 的普通库中，仅在探针读取指令时将恢复偏移的掩码 `0x08` 所在位翻转，九次均被拒绝。文件不变。

〔观测〕[音频输入](../tools/audio_resource_paths.py)在延迟加载库中模拟 `Scene` 表命中，逐次核对 `FileAccess.get_file_as_bytes` 的键、签名 `0x27481657`、借用归还和实际传入路径。未测首次查找耗时。配色和位置通知在写表后核对入队现场，重开时的士兵通知另追踪到 `GraphwarSoldierManager`。

〔逐位〕[曲线显示](../tools/function_draw_reveal.py)在行进和冻结两个时钟下分别比较 497 帧、4,207 次追加、2,088 次曲线头部更新与 7 次排队删除。[粒子时钟](../tools/particle_clock.py)的常规对照每份玩家库核对了 9,723 个子步。遇到 `next_u64` 被内联时向随机数缓冲写一个完整字，由客体推进索引并完成 `f64` 转换。〔未知〕替代引擎方法的调用记录不能证明最终像素或扬声器输出。

## 406. 两份绑定的回放与画面检查

〔观测〕[进度跳转](../tools/replay_seek_tail.py)用暂停、客户端帧与根借用界定内联区间，五条轨迹比较 73 个边界。[事件注入](../tools/replay_injection_scope.py)按绑定配对普通库与录像库，各 68 例。存储路径如出现额外的 `RefCounted` 类型检查，核对文件句柄和实例号。

〔逐位〕[读取再保存](../tools/replay_corpus_pair.py)在这两份普通库上分别跑了全部 401 份冻结语料。与原版同样重写 103,183 条事件，覆盖 32 种事件。相对输入文件，80 份共 101 行只改变 `FunctionPoints.end_x` 的数值文本，其余 321 份压缩结果与输入逐字节相同。两端重写结果之间没有差异。17 个内存样本另有 16 次提前写返回槽和 11 例释放尺寸差异，见 §298。

以下复跑 §404–406。`A`、`B` 分别是 §400 的 0.5.5 预载、477501f 延迟普通库，`AV`、`BV` 为各自录像库。`P` 为已安装对照依赖的 Python。`--inline-grid` 仅适用于对应构建。

```bash
set -e
for lib in "$A" "$B"; do
  video="$AV"
  grid=(--inline-grid --source src/graphwar_nodes.rs)
  if [[ "$lib" == "$B" ]]; then video="$BV"; grid=(); fi
  run_pair() { "$P" -B "re/tools/$1.py" --check --player "$lib" "${@:2}"; }
  for tool in event_pump_pair tick_return setup_options_pair audio_resource_paths audio_wav_pair \
      color_position_scope replay_seek_tail replay_storage_pair curve_lookup_order function_draw_reveal \
      life_restart_order particle_clock path_grid_oracle plane_stack soldier_removal_entry turn_missing_team; do
    run_pair "$tool"
  done
  run_pair node_query_pair "${grid[@]}"
  run_pair replay_injection_scope --video "$video"
  run_pair replay_corpus_pair --all --previous
done
```

## 407. 玩家库和开发库固定绑定版本

〔观测〕§376 的 Android 路径含 `477501f`。在根包与研究包的清单中都固定 [gdext 的提交](https://github.com/godot-rust/gdext/commit/477501f5318e9a46535dd5a187a9dd7eb1fc9d36)，开启 `lazy-function-tables`。锁文件中七个绑定包版本为 0.5.4。录像器沿用这版 `godot::sys::is_initialized` 的名称。〔推断〕§377 的接口名、空值位置与消息支持 [0.5.1 生成输入](https://github.com/godot-rust/godot4-prebuilt/commit/3a0f8c3db2157974b18e14acb1d082ea4b6dcf5c)，本项目锁定到该提交。仅凭生成物无法确定原作者选用的完整提交或锁文件。

〔观测〕两份清单各对 Linux x86-64、Windows MSVC x86-64、Android ARM64 运行 `cargo tree`。六组从 `godot` 到 `godot-core` 和 `godot-ffi` 都启用了延迟方法表，后两个包的特性名是 `codegen-lazy-fptrs`。另查 Rust 1.99.1 的 Linux 玩家 ELF。普通库 `5ccef522` 与录像库 `b4937fe8` 的绑定块均为 `0x14f8` 字节，就绪位在 `+0x14f0`，方法表间隔为 `0x80`。依赖图与成品检查分开进行。

〔观测〕[构建脚本](../../build_support/client_toolchain.py)按仓库单独选择 Git 来源。本地三份裸仓模拟直连和代理，八种缓存组合都能按锁文件离线解析。另用中文带空格目录下的最小本地库验证三种稀疏镜像、每种五个别名。重复定义时 Cargo 均返回 101。识别离线错误中的同源别名后，15 组均可编译，配置文件逐字节不变。这里未测试代理带宽。网络错误、锁文件校验失败和编译失败的不同处理见[构建步骤](18-build.md)。

〔逐位，限样本〕在普通玩家库上重跑 [§334 的同步期补交](../tools/campaign_late_input.py)。21 关、94 回合、98 发共 39,731 个坐标对和 213,246 字节下行数据相符。11 关到上限结算，10 关到玩家第二次发射结算。机器人按脚本发射，未测搜索。

```bash
set -e
for pkg in gw2-rebuild gw2-re; do
  for target in x86_64-unknown-linux-gnu x86_64-pc-windows-msvc aarch64-linux-android; do
    cargo tree --offline --locked -p "$pkg" --target "$target" -i godot-ffi \
      --no-default-features --features player-build --edges features
  done
done
"$P" -B re/tools/test_client_build.py -k test_cargo
"$P" -B re/tools/gdext_layout.py --mode lazy --arch x86_64 "$PLAYER" "$VIDEO"
"$P" -B re/tools/campaign_late_input.py --check --player "$PLAYER"
```

## 408. 固定方法表后的成品复核

〔观测〕§407 的 Linux 普通版、录像版与开发版（`4fc07e11`）分别使用独立场景副本。每份检查了 11 组启动和 6 组鼠标操作。仅开发版记录启动调用和权限回调，每侧各为 448 和 11。另跑 [录像退出](../tools/replay_clip_exit_scene.py)，从头进入与已有进度两组各比较 19 和 61 帧，包含退出后两帧。开发版用本地自备资源通过 24 个场景检查和 `selftest` 的 783 项断言，这两项属于回归。

〔观测〕沿用 §403 的 11 场与原归档。每个进程的绑定建表次数均为原版 32、普通玩家版 32，主线程未见诊断建表。房主和远端各有 174 次非轮询业务建表。允许轮询次数变化的两场中，`p3_bot_case1` 的主线程业务总数分别为 2,193 和 2,436，去掉轮询三元组后同为 321。`p3_bot4_rematch` 为 2,630 和 2,651，去掉轮询后同为 176。此处不把总次数相近当作按序相等，重新订阅和线程交错的限制仍见 §403。

〔观测〕在 Linux 的独立目标目录交叉链接 Windows GNU x86-64 库（`f08c6a3f`）和 Android ARM64 库（`08792af1`）。检查了两份文件的架构与入口。Android 的 [格子加载](../tools/android_grid.py)内联到初始化函数中，`0x436440` 处进入加载逻辑，`0x425140` 更新选择。14 组事件轨迹与原版相同，包括完整替换时的 102 次引用检查。对照的 0.5.5 预载版（`7e7d5588`）在替换时缺少这 102 次。此次使用 ARM64 机器码模拟，见 §396 的边界，未测这两份文件在设备上的启动。

〔观测〕首次同时构建录像和普通配置时，隔离检查读到含录像模块的依赖文件，报 83 个 `src/` 文件。两个构建会写入同一路径。指定保存的普通版库与对应的依赖文件复核通过。随后把交叉构建和隔离检查放在独立的 `CARGO_TARGET_DIR`，同一目录的两种录像配置依次运行。普通版 82、录像版 83，均另有 4 份 `compat/`，均无 `re/` 路径。这里验证编译输入。从完全移除研究目录的归档运行构建脚本仍须另验。

```bash
set -e
# 使用三个完整的临时客户端目录，每个只放本次指定的库
"$P" -B re/tools/root_ready_scene.py --check --client "$DEBUG_CLIENT"
for c in "$PLAYER_CLIENT" "$VIDEO_CLIENT"; do
  "$P" -B re/tools/root_ready_scene.py --check --ui-only --client "$c"
done
"$P" -B re/tools/hashmap_order_scene.py --client "$PLAYER_CLIENT" --strict-main --check --all --p1-tail
"$P" -B re/tools/replay_clip_exit_scene.py --check --client "$VIDEO_CLIENT"
"$P" -B re/tools/check_player_build_isolation.py --check --target-dir "$ISOLATED_TARGET"
"$P" -B re/tools/check_player_build_isolation.py --check --target-dir "$ISOLATED_TARGET" --video-codecs
# --old-lazy 对应此处使用的 477501f 延迟组，EAGER 为 0.5.5 预载对照
"$P" -B re/tools/android_grid.py --check --player "$EAGER" --old-lazy "$ARM"
"$P" -B re/tools/android_player_controls.py --player "$EAGER" --old-lazy "$ARM"
```

## 409. 事件中的正指数与带符号零

〔观测〕[依赖路径与压缩调用](../tools/replay_codec_lineage.py)核对 Linux、Android、Windows 和两种 macOS 架构的 2.0.60 原件，均有 `serde 1.0.204`、`serde_json 1.0.121`、`flate2 1.0.30` 和 `miniz_oxide 0.7.4` 的注册表路径。Linux 与 Android 还含 `/rust/deps/` 下的 `miniz_oxide 0.8.9`，不能因此把它归给回放。复原端两个清单均固定前两项，保留玩家版的默认浮点解析。〔未知〕原始锁文件、`serde_derive` 和 `ryu` 的精确版本及全部特性组合。复原端分别用 1.0.204 和 1.0.23。

〔逐位，限样本〕[边界值对照](../tools/serde_wire_pair.py)在五份原件中各执行 40 个 `PosInfo` 帧，同时检查解码后字段、传入格式化函数的三次浮点位型和整帧重编码。Linux `0x3cb81e` 为格式化返回点，槽 `0x9bada0` 指向 `0x74eaa0`。Android 入口为 `0x6c69a8`，Windows VA 为 `0x1804acc30`，macOS Intel 和 ARM 分别为 `0x3d0bf0`、`0x356d64`。位型 `0x4341c37937e08000` 在原版写成 `1e16`，此前玩家版写成 `1e+16`。位型相同，额外的加号改变了报文长度和回放压缩结果。

| Linux 独立构建（SHA-256 前八位） | serde_json | serde | 有差异的帧 / 40 | 有差异的单条回放 / 40 |
| --- | --- | --- | ---: | ---: |
| `b3fe540f`，仅先改 §410 的交接顺序 | 1.0.154 | 1.0.229 | 16 | 16 |
| `c390c27d`，切换 JSON 库及其格式化依赖 | 1.0.121 | 1.0.229 | 0 | 0 |
| `4c0705df`，同步 serde 与派生宏 | 1.0.121 | 1.0.204 | 0 | 0 |

〔逐位〕上述 `1e16` 的单行回放在刻 7，原版保存后 98 字节，附加加号的版本为 99 字节。把外层刻数写成 `18446744073709551616` 时两端均丢弃该行。原版拒绝时的临时错误文本含 `1.8446744073709552e19`，旧版在指数前另有加号。该文本取自释放前的缓冲区，未验证界面可见性。

〔逐位〕[六类报文](../tools/serde_float_slots.py)的 17 个浮点位置各测 12 个数字。Linux 和 Android 原件与新版 Linux 玩家版的 204 帧均一致，旧版另有加号的为 51 帧。〔观测〕研究构建开启 `arbitrary_precision` 后，如先读到 `Value` 再用 `from_value`，1.0.121 在 17 个裸 `-0` 样本丢失符号。实际收包直接读出 `GraphwarEvent`，这些值均为 `0x8000000000000000`。[混合帧回归](../tests/graphwar_event.rs)还同时检查大正指数和最小负次正规数。

```bash
set -e
"$P" -B re/tools/replay_codec_lineage.py --check
"$P" -B re/tools/serde_wire_pair.py --check --player "$PLAYER"
"$P" -B re/tools/serde_float_slots.py --check --player "$PLAYER"
# 可选的旧格式对照。OLD_JSON 已含 §410 的读取调整，仍用 1.0.154
"$P" -B re/tools/serde_wire_pair.py --check --player "$OLD_JSON" --previous
"$P" -B re/tools/serde_float_slots.py --check --player "$PLAYER" --previous "$OLD_JSON"
```

## 410. 读取完成后何时交出事件向量

〔观测〕Linux 原版 `load_game` 从 `0x3d7950` 开始，`0x3d8342` 调用文件的 `unreference`，`0x3d837e / 0x3d838a` 才写调用方的返回槽。异常表 `0x98bd0` 中的 `[0x3d8335, 0x3d8352)` 指向 `0x3d8626`。此处先清理路径，再经 `0x3d8671 → 0x3e6c00` 释放已收集的事件，最后清理文件名。Android ARM64 原版 `0x3da370` 的异常表 `0x876a4` 也把 `0x3da548` 的调用导向仍持有事件向量的清理分支 `0x3da8a0`，正常返回的首次写入在 `0x3da580`。

〔推断〕与两端顺序相容的写法是先声明事件向量，再生成路径，按 `&String` 打开文件，在文件、输入、解码器和明文仍存活时逐行追加。玩家版由 `get_buffer(10_000_000)` 限制输入，离线字节入口自行截断。原始局部变量名和循环写法未定。

〔观测〕[Linux](../tools/replay_reader_unwind.py) 与 [Android](../tools/android_reader_unwind.py) 各运行正常返回和故障注入。后者在释放文件时转至该调用点登记的清理入口，停在调用 `_Unwind_Resume` 前。表中只列仍存活的事件相关分配，单位为字节。旧库来自 `c6ecb172`，哈希均取 SHA-256 前八位。

| 目标和样本 | 原版 | 旧库 | 此次玩家库 |
| --- | --- | --- | --- |
| Linux，名称 `hello` | `9a538115` 未写，空 | `5ccef522` 已写，5、320 | `2c4d7f78` 未写，空 |
| Android，名称 `hello` 和 `second` | `8a612e95` 未写，空 | `08792af1` 已写，5、6、320 | `7d2c64ed` 未写，空 |

〔未知〕正常引擎中该处能否展开异常、是否会留下长期泄漏。正常探针让 `unreference` 返回假，最后一次引用的引擎析构未覆盖。

〔观测〕Godot 调试库用独立存档跑到第 7 关结算并自动写出 85 条事件（1,373 字节），在第 0 关中途退出写出 61 条（769 字节）。回看后没有新增文件。冻结目录显示 390 行。长度与条数是本次实测值，随时序变化。

```bash
set -e
"$P" -B re/tools/replay_reader_unwind.py --check --previous "$OLD_LINUX" --player "$PLAYER"
"$P" -B re/tools/android_reader_unwind.py --check --previous "$OLD_ARM" --player "$ARM"
GW2_BROKER_ADDR=off "$P" -B re/tools/live_replay_check.py --client "$DEBUG_CLIENT"
```

## 411. 同一份回放代码在两套 Linux 工具链上的表现

〔观测〕在 §409、§410 同一份候选源码上，用 Cargo 1.99.1、相同锁文件、两个独立目标目录编译普通玩家库。依赖信息列出的 86 个源输入同名同内容。159 个库的构建指纹逐项核过名称、配置、特性、编译种类、编译选项和直接依赖名。1.96.0 的旧式符号由[专用解析器](../tools/replay_legacy_sites.py)结合调用点定位。下表列出该次构建的 SHA-256 前八位。

| Linux 库 | rustc | LLD | 录制器末状态为空时的字节 | 17 例中释放尺寸或对齐有差异 |
| --- | --- | --- | ---: | ---: |
| 原版 `9a538115` | 1.96.0 `ac68faa20` | 21.1.0 | 8 | 基准 |
| `30dd223c` | 1.96.0 `ac68faa20` | 22.1.2 | 8 | 0 |
| `4c0705df` | 1.99.1 `58cf8f9c3` | 23.1.1 | 255 | 10 |

〔逐位〕三份库在 17 例中各打开成功 16 次，检查 111 行，保留 74 类共 92 条事件。保存明文共 7,033 字节，gzip 共 2,138 字节，各例与原版相同。两份新库均未在释放文件前写返回槽。1.96.0 的 148 次释放按序比较尺寸与对齐均相同。

〔观测〕1.99.1 的 9 例文本缓冲容量翻倍，另有 `plain` 和 `crc` 的错误外层对象从 24 字节变为 40 字节，对齐均为 8。两类在 `crc` 重叠一次。Linux 原版经 `0x3d802b → 0x3e6430` 释放 I/O 错误，1.96.0 走 `std::io::error::Error` 析构，1.99.1 走 `core::io::error::CustomOwner::drop`。〔推断〕这些样本的剩余差异与整套工具链有关。标准库、LLVM 和链接器也随编译器变化，无法单独归因于某一项。原版完整编译参数仍〔未知〕。

〔逐位〕两份玩家库各与原版重写 401 份冻结语料的 103,183 条事件，32 类。两端明文合计 10,608,222 字节，压缩后 1,025,938 字节，逐文件相同。原始输入共 1,025,984 字节，其中 321 份原样写回，其余 80 份共 101 行只改变 `FunctionPoints.end_x` 文本。§410 的 `2c4d7f78` 也复核了全库。

```bash
set -e
# R96 和 TC 指向两套工具链。使用相同的 Cargo，OUT 选空目录
for tc in "$R96" "$TC"; do
  out="$OUT/$(basename "$tc")"
  RUSTC="$tc/bin/rustc" RUSTDOC="$tc/bin/rustdoc" CARGO_TARGET_DIR="$out" \
    cargo build --offline --locked -p gw2-rebuild --release --lib --no-default-features --features player-build
  lib="$out/release/libgw2_rebuild.so"
  "$P" -B re/tools/replay_corpus_pair.py --check --player "$lib" --all
  "$P" -B re/tools/replay_storage_pair.py --check --player "$lib"
  "$P" -B re/tools/replay_reader_unwind.py --check --player "$lib"
done
```

## 412. 回放压缩调用点与校验值

〔观测〕[压缩调用对照](../tools/replay_codec_lineage.py)在 Linux 与 Windows 2.0.60 保存并读回同一条合成事件。Linux `0x73f6e3` 经槽 `0x9be270` 尾跳 `0x749720`。接收者偏移 4 的值随数据分段更新为相应 CRC，偏移 8 和 16 的计数随之增长。结合 Android 与 macOS 具名调用，`0x749720` 对应 `crc32fast::Hasher::update`，`0x749750` 是它下游的标量路径。`seq_align.tsv` 与 `seq_align_conv93.tsv` 仅按顺序与大小给出的 `Adler32::write` 和 `Hasher::update` 候选均不适用于这两个地址。保留两张自动生成的候选表供复算。

〔逐位〕两端各观测到写入 47 字节，读回按 32、15、0 字节更新校验，gzip 同为 56 字节，SHA-256 为 `e1eaaf2d723416bd27fb79d1b4dc0d4059157ac4766c47510fe7dd05648a1ede`。

〔观测〕Windows 更新入口为 VA `0x180488720`。另一路 `combine` 中 `0x18048887e` 引用的源码位置含 `crc32fast 1.4.2`，本例未调用 `combine`。`9d8211e3` 锁定的是 1.5.6。改用 1.4.2 的验证见 §417。其余四份原件的精确补丁版本〔未知〕。

〔观测，本项仅静态〕Android `0x6b9338 → 0x6c13ec`、Intel Mac `0x3c1cb0 → 0x3cbbd0`、Apple Silicon Mac `0x349e7c → 0x3522d4` 均为 `flate2::crc::Crc::update` 到 `crc32fast::Hasher::update`。这次定位未运行三端的压缩代码，后续执行见 §418。复跑用 §409 的 `replay_codec_lineage.py --check`。

## 413. 依赖变化后的内联与绘制复核

〔观测〕§410 的 Linux 玩家库把参数转换并入 `ExAddChild::new`。其他样本还把 `Line2D` 构造和类型检查并入绘制。[曲线检查](../tools/function_draw_reveal.py)沿当前调用者识别这些路径。在推进与冻结两种时钟下，分别对照 497 帧、4,207 次追加、2,088 次头部更新、7 次排队删除，轨迹摘要与原版一致。

〔观测〕[粒子检查](../tools/particle_clock.py)增加对内联取样点的识别，通过实际的线程句柄返回点供给同一输入。`--full` 中 15 组原版与玩家库对照的粒子和圆心位型一致，另 9 组帧调度只在原版执行。五个可识别的取样位置只实际执行了三个。未比较真实随机源或屏幕像素。

〔观测〕[截图生命周期](../tools/screenshot_lifetime.py)在 `save_png` 被内联时仍检查图片的持有、保存和释放。21 例共 122 步，22 次 PNG 调用，19 次到期刷新。[访问顺序](../tools/screenshot_access.py)另测 9 帧，写入和调用均匹配，读取序列 9 帧都不同。`--exact-reads` 应拒绝该库。

〔观测〕Android ARM64 的 `--player` 现在可直接使用 §407 的延迟绑定库。§410 的 Android 库通过了商店 14 例、档案 96 例、控件及 WAV 检查。实测基于原件和玩家库机器码，Godot 接口按探针替代。§408 的旧命令仍可用于预载对照。

```bash
set -e
for tool in function_draw_reveal screenshot_lifetime screenshot_access; do
  "$P" -B "re/tools/$tool.py" --check --player "$PLAYER"
done
"$P" -B re/tools/particle_clock.py --check --player "$PLAYER" --full
"$P" -B re/tools/android_grid.py --check --player "$ARM"
"$P" -B re/tools/android_player_controls.py --player "$ARM"
"$P" -B re/tools/android_profile_pair.py --check --player "$ARM"
"$P" -B re/tools/android_wav.py --check --player "$ARM"
```

## 414. 录像器在追加后读取哪个事件

〔观测〕Linux 2.0.60 的 `GraphwarGameRecorder::save_event` 先在 `0x3d5038` 取时钟，`0x3d5044` 调事件克隆。向量长度写入后，判定是否保存用的是传入事件。各库位置如下，最后一列只在状态事件上执行。

| 原件 | 调克隆 | 写长度 | 读原事件标签 | 读原状态 |
|---|---|---|---|---|
| Linux | `0x3d5044` | `0x3d50ea` | `0x3d50f2` | `0x3d50f7` |
| Android | `0x3d7be8` | `0x3d7c4c` | `0x3d7c60` | `0x3d7c6c` |
| Intel Mac | `0x4c640` | `0x4c688` | `0x4c690` | `0x4c695` |
| Apple Silicon Mac | `0xef758` | `0xef7c0` | `0xef7c4` | `0xef7d8` |

〔观测〕后三行为静态检查。Android 在写长度后还有向量元素的写入。Linux [读写跟踪](../tools/replay_record_order.py)依次送入状态 2、字符串事件、状态 6、6、1。原件和复原端都在长度更新后读原标签 5 次、原状态 4 次。首次进入 `EndingGame` 保存并清空，再次收到它时保留，返回 `Setup` 时清空后才写入状态 1。`9d8211e3` 把克隆值交给 `record`，追加后没有这些原事件读取。〔未知〕相同的输入最终存盘相同，尚无仅由这项读取顺序造成的玩家可见差异。

〔观测〕玩家版的 `save_event` 通过事件订阅接收引用。用于注入存储的构造与调用位于[研究区的存储接口](../scaffold/replay_store.rs)，[离线模型](../scaffold/replay_recorder_model.rs)另提供独立构造和缓冲检查。〔未知〕`register`、`append`、`write_game` 是当前实现的共用步骤，原版内部是否有相同的函数边界仍待证。

## 415. 自动保存时的路径和文件生命周期

〔观测〕Linux `0x3d5760` 创建目录，`0x3d5765` 取时。秒数先占一份独立的十进制字符串，再分配 15 字节的 `user://replays/` 前缀并追加。`0x3d58a4 → 0x3eaff0` 传递完整字符串的引用，模式为 2。关闭文件后释放明文和文件引用，清空事件，再释放路径、秒数。[路径检查](../tools/replay_path_pair.py)用五个秒数和五个故障分支对照。旧库省去独立秒数字符串，向文件接口传 `&str`。

〔观测〕目录创建失败仍尝试打开，打开失败不关文件。写入压缩流失败时先关文件再释放压缩工作区，结束压缩失败时次序相反。保存缓冲失败时仍关文件。故障由探针注入。另见[状态和存储对拍](../tools/replay_storage_pair.py)的 72 个状态组合、20 步连续操作、20 份逐字节 gzip 和 3 个错误分支。

〔观测〕撤去目录替身并保持绑定未初始化，Linux 原件从 `0x8b32ec` 调 `0x8cf4b0`，在 `not_live_panic` 入口仍有两条事件。新玩家库到同一类入口。旧库两次检查初始化，跳过文件操作并清空。〔未知〕正常引擎中能否到达此分支、发生异常后如何收尾。纯 Rust 的两个战役生命周期测试只对当前测试线程接收编码结果，解压唯一的自动回放并逐行检查到 `EndingGame`。这部分只作回归检查。

`PLAYER` 为当前 Linux 玩家库，`PREVIOUS` 为 `9d8211e3` 同配置库。下面两个 `--previous` 分别要求旧的读取和路径特征。

```bash
set -e
"$P" -B re/tools/replay_record_order.py --check --player "$PLAYER" --previous "$PREVIOUS"
"$P" -B re/tools/replay_path_pair.py --check --player "$PLAYER" --previous "$PREVIOUS"
"$P" -B re/tools/replay_storage_pair.py --check --player "$PLAYER"
"$P" -B re/tools/replay_corpus_pair.py --check --player "$PLAYER" --all
```

## 416. 检查点取文件末条时刻

〔观测〕[原版检查点实验](../tools/replay_player_oracle.py)只送入 `GameNameInfo`，避免引入其他状态和特效检查点。Linux `0x3d7950` 解压并保持文件顺序，`0x3d6d70` 生成两组检查点。Android `0x3d9878` 接收相同事件的字段投影，这一项未在 Android 读取文件。

| 输入时刻，按行排列 | 普通检查点 | 剪辑检查点 |
|---|---|---|
| 50、3 | 3 | 3 |
| 3、50 | 50 | 50 |
| 50、0 | 0 | 0 |
| 10、70、2 | 2 | 2 |

〔观测〕`last_tick` 取最大值的用途限于[离线模型](../scaffold/replay_reader_model.rs)。玩家端保留目录发现和 gzip 读取。另对 401 份原始回放、103,183 条事件核对 2,754 个普通检查点、1,591 个剪辑检查点和 5,568 次查询。复跑用 `"$P" -B re/tools/replay_player_oracle.py --check`。〔未知〕这四组输入没有覆盖混合状态下所有跳转行为。

## 417. Linux 压缩校验的版本对照

〔观测〕保持 §409 的序列化和压缩依赖，仅把锁文件的 `crc32fast` 从 1.5.6 调为 Windows 路径所见的 1.4.2。[Linux 校验探针](../tools/replay_crc_pair.py)对照 2.0.60 和 rustc 1.96.0 的普通玩家库，核对完整函数范围与实际寻址目标。

| Linux 起点 | 用途 | 字节数 | 指令数 | RIP 相对寻址字段数 |
|---|---|---:|---:|---:|
| `0x749490` | PCLMUL 计算 | 516 | 102 | 4 |
| `0x7496a0` | 初始化 | 125 | 40 | 3 |
| `0x749720` | 更新时分派 | 39 | 15 | 0 |
| `0x749750` | 标量更新 | 1,061 | 224 | 3 |

〔逐位〕四段共 381 条指令，1,741 字节中 1,713 字节相同，差异均在 10 个已解码的相对位移字段内。保留其余字节后相同。逐项检查三块 SIMD 常量、16 KiB 表、功能检测和 `_xgetbv` 等目标。另以四组检测缓存值核对分派，标量和向量各 30 次更新，所查状态字节及计数与原件一致。调用路径包括长度小于 128 和有标量收尾的情况。

〔观测〕此处 Linux 的状态偏移 0 为分派标签，4 为 CRC，8 为累计长度。1.5.6 样本在偏移 0 存长度、8 存 CRC，分派和标量实现都不同。两个版本可以给出相同的校验值。〔推断〕选择 1.4.2 能同时解释 Windows 源码路径和这四段 Linux 指令。〔未知〕无法排除产生同一代码的其他补丁版本或私有改动。

用 §411 的 rustc 1.96.0 独立构建，令 `PLAYER96` 指向该库，再运行 `"$P" -B re/tools/replay_crc_pair.py --check --player "$PLAYER96"`。改变编译器后需重新核对机器码。

## 418. Android 和两种 Mac 的回放压缩代码

〔观测〕[Android 对拍](../tools/android_crc_pair.py)在 ARM64 原件与玩家库上，从 `load_game` 读入两条房名事件，再把交出的事件向量送入 `save_game`，运行到转换为引擎字节数组的调用处。时间和文件接口为替身。原件 `0x46f05c` 分段更新 32、32、53、0 字节，`0x3d8714` 更新 117 字节。

〔逐位〕原件与新旧库写出的 gzip 同为 93 字节且内容相同。原件 `0x6b9338` 和 `0x6c13ec` 两段合计 1,164 字节，与新库相比 1,152 字节相同。其余差异只涉及尾跳与两组已核实的查表地址。另做 201 次连续更新，核对 CRC、累计长度和前后保护区。〔观测〕内层长度在偏移 0，CRC 在 8，外层长度在 16。`9d8211e3` 另读偏移 12 的分派字节，测的是其标量分支。

〔观测〕[Mac 原件实验](../tools/macos_replay_crc.py)从编码后的 JSONL 到 gzip，解压至读者判断结果的分支。Intel 写入区间为 `0x4d036 → 0x4d4ba`，读取为 `0x9227a → 0x92338`。Apple Silicon 对应 `0xeff98 → 0xf0300` 和 `0xbadbc → 0xbae44`。替代内存接口及 Intel 的功能检测缓存。Intel 的状态字段顺序与 §417 相同，Apple Silicon 与上面的 Android 相同。三条路径以 `0x1ffffffff` 为初值追加 129 字节后，内层计为 `0x200000080`，外层计为 128。

〔逐位〕将 §412 的 47 字节输入重复 1、4、128 次，Intel 标量、Intel PCLMUL、Apple Silicon 查表各产生 56、74、98 字节 gzip，同输入下三路完全相同。〔观测〕单条输入分别翻转尾部 CRC、原始长度的一位，六例都留有完整文本但进入失败分支。只检查是否解出文本会漏判这些错误。

〔未知〕以上为本机离线执行发行库片段，未覆盖设备文件系统、完整引擎、Android 旧库加速分支或正式依赖锁文件。

`ARM` 为当前 Android ARM64 玩家库，`ARM_PREVIOUS` 为 `9d8211e3` 同配置库。只对拍当前库时可省去 `--previous` 参数。

```bash
set -e
"$P" -B re/tools/android_crc_pair.py --check --player "$ARM" --previous "$ARM_PREVIOUS"
"$P" -B re/tools/macos_replay_crc.py --check
```

## 419. 录制器切换后的场景与检查工具

〔观测〕在临时用户目录中运行[开发版录制检查](../tools/live_replay_check.py)。本次战役结束自动保存 91 条事件，末条为 `EndingGame`。中途退出保存 61 条事件，没有结局。回看未增加录像。事件数随运行而变。目录刷新另外从冻结样本得到 390 个菜单行，逐行检查名称、文字和图标。此项为复原端回归。

〔观测〕[剪辑退出检查](../tools/replay_clip_exit_scene.py)同时跟踪寄存器和栈中暂存的根节点，核实状态、空值、回放模式和写入器来自同一接收者。原版与录像版在首次播放时各跟踪 19 帧、已有进度时各 61 帧，包含退出后两帧。两组都检查主音频总线、调用次序、写入器状态和输出文件。复跑环境和限制见 §408。

〔观测〕[Android 商店检查](../tools/android_grid.py)沿调用者分别选取按钮构造和类型转换的位置。原件在 `0x44e020` 和 `0x44e238` 调两项操作。玩家库 `418e0c2a` 中两层宿主包装已内联，`0x401894` 和 `0x401950` 直接调用 `default_instance` 和 `owned_cast`。按实际入口传参和读取返回值后，14 组所查事件一致，整页载入 1,475 条事件，其中 102 次引用检查。没有实测该库的手机画面。

〔观测〕完整菜单核验要求冻结语料。缺失时 `--require-snapshot` 或 `GW2_REQUIRE_REPLAY_SNAPSHOT=1` 会让命令失败。可选模式明确跳过缺样本的列表检查，仍测录制。只要目录存在，都要先通过登记的文件名、文件数和内容摘要校验。[读取器](../tools/replay_reader_oracle.py)和[检查点](../tools/replay_player_oracle.py)始终要求完整语料。读取器的 `--gzip-bytes` 将校验信息写到标准错误，标准输出只传压缩数据。

```bash
set -e
GW2_BROKER_ADDR=off "$P" -B re/tools/live_replay_check.py --client "$DEBUG_CLIENT" --require-snapshot
"$P" -B re/tools/test_live_replay_check.py
"$P" -B re/tools/replay_reader_oracle.py --check
"$P" -B re/tools/replay_player_oracle.py --check
"$P" -B re/tools/android_grid.py --check --player "$ARM"
"$P" -B re/tools/android_player_controls.py --player "$ARM"
```

## 420. 轮询后端与写回断线状态

〔观测〕[状态切换](../tools/root_transitions.py)从借用后端跟踪到第一次读旧状态。Linux 2.0.60 在 360 个有客户端的常规样本中先共享借用后端和模块表，取得状态管理器强引用，归还表，读状态（`0x3a6bf0`），释放强引用（`0x3a6bf8`），再归还后端（`0x3a6c08`）。读状态时管理器借用槽为 0，仍有冲突检查。其余 45 个缺客户端的样本只借用和归还后端。旧玩家库 `832c1764` 读取时该槽为 1，先还后端才还管理器。现在用局部变量保存状态值，令临时句柄先析构。此处没有去掉 `RefCell::borrow`。

〔观测〕[断开](../tools/disconnect_phase.py)的 238 组中，5 组前态已断开，其余 233 组在持有独占借用时按服务器、LAN、目录连接顺序写回空值。原件写点为 `0x3a7376 / 0x3a73c1 / 0x5152d9`。198 组先停已有服务，另 35 组服务原已为空。旧库在后 35 组只写服务器。现在停止动作仍取决于服务存在，写回移至条件外。研究端单独维护诊断计数，调用者检查槽状态。空值按各库构造器判定。缺标签的 90 组停在失败入口，未执行异常展开。

〔观测〕两条[战役路径](../tools/campaign_root.py)各 96 组。主动退出检查进度 96 次，切到准备页检查 84 次。两条路径各调用保存两次。检查器允许编译器把控制流拆到借用检查的另一侧，仍核对指针来源和最终写入。

```bash
set -e
"$P" -B re/tools/root_transitions.py --check --player "$PLAYER" --before-scope "$OLD"
"$P" -B re/tools/disconnect_phase.py --check --player "$PLAYER" --before-scope "$OLD"
"$P" -B re/tools/campaign_root.py --check --player "$PLAYER"
```

## 421. 根命令读取缓存和写日志的先后

〔观测〕[按钮检查](../tools/root_command_scope.py)从 Linux `0x3b0830` 进入。四组 `unlock_skins` 都只检查根节点已有的接收者。命中时由 `0x3b1e7c..0x3b1ec9` 沿原句柄延后调用 `purchase_graphwar_support`，释放返回值。缺缓存时即使递归查询的替身能命中也不补查。原件没有旧库额外的克隆、找节点或 `has_method` 调用。此处用替身记录，未发起购买。未证缓存缺失时按钮在真实商店可见。

〔观测〕四组选关样本中，原件 `0x3b2b24` 先判断是否已选，依次借用后端启服、连接、建关。第三次独占（`0x3b2ba0`）内才在 `0x3b2bac / 0x3b2bb3` 读键地址和长度。保留两份合法缓冲区，在连接期间把 `level_2` 换为 `level_19`，建关拿到新键，旧库拿到旧键。另八个未命中的命令按传入的指针和长度转发。注入只定位读取时机，实际换键的可达性未知。

〔观测〕两个权限等待分支（原行 513、532）和解锁（613）先读时钟、格式化前缀并复制正文，再独占日志，拼接写入，归还借用，释放正文。对前缀和正文分别注入标记，入列文本能同时看到两者。原件三处均调 `0x44dcf0`，在 `0x44dd28` 写向量长度。普通玩家库 `24c42adf` 的前两处在 `0x4d1128` 写长度，第三处内联到 `0x418b37`。三处写入时都仍持有独占借用。独立调用边界和借用失败的源码行列有差异。强制内联是复原端的代码生成选择，原作者属性未知。

〔观测〕[日志探针](../tools/root_log_order.py)另外运行四种正常情形、四种已有借用的情形、六种线程本地槽状态及两种录像结尾。实例路径包含下表六个写点。根节点就绪先生成时间前缀。权限回调还要把权限名转成独立字符串，写日志并释放正文后才清除等待位。图片目录保留引擎字符串到正文格式化。旧库在部分入口拿到独占后才取时，常规最终文本仍相同。全局路径 `0x3b6b20` 先成功借到外层槽和内层日志才取时，单次格式化。长度写入、内层归还、外层归还分别为 `0x3b6bfa / 0x3b6bff / 0x3b6c0a`。

|原版行与场景|写向量长度|归还借用|
|---|---|---|
|1302 就绪|`0x3a2f70`|`0x3a2f74`|
|861 权限|`0x3b50a8`|`0x3b50ad`|
|904 目录|`0x3b0251`|`0x3b0255`|
|939 截图|`0x3a5d1f`|`0x3a5d23`|
|1022 摘要|`0x3a8681`|`0x3a8685`|
|1096 片段|`0x3a78c9`|`0x3a78cd`|

```bash
set -e
"$P" -B re/tools/root_command_scope.py --check --player "$PLAYER" --previous "$OLD"
"$P" -B re/tools/root_log_order.py --check --player "$PLAYER" --video "$VIDEO" --previous "$OLD"
```

## 422. 截图和录像是否查询显示名

〔观测〕Linux 原件在 `0x3a57ad` 确认无需等待后，`0x3a57ba` 检查屏幕表长度。普通片段在 `0x3b1a0c`，摘要在申请权限后的 `0x3b3af1` 查 `PlayScreen`。摘要导航后在 `0x3b3d17` 再查。三条路径均未向显示服务问名称。旧玩家库会先问名称，得到 `headless` 时跳过取图。现在这层保护仅保留在研究配置。未编入录像编码器时仍提示缺少录像支持。

〔观测〕[截图](../tools/screenshot_lookup.py)覆盖两种模拟显示名、屏幕有无与五种帧，共 20 例。[录像](../tools/video_display.py)对两种显示名分别运行 9 个启动和 33 个失败场景，并把两处查表临时换为询问显示，均被拒绝。外部图像、时钟、权限和引擎均用替身。真实无头设备能否进入保存路径、是否会提供有效纹理，仍属未知。

〔观测〕[截图访问](../tools/screenshot_access.py)还区分读取宽度与写入效果。原件在 `0x3a5789` 按字节判断倒计时标签，两版工具链的普通库读四字节。普通库省去后续录像检查，录像库存在合并读取。九帧所见调用与写入序列相同，读取序列仍有差异。1.96.0 的旧式符号按视口方法内的 `PlayScreen`、长度 10、根对象 `+0x158` 和实际哈希目标识别，区分是否先保存接收者。对应普通库另过 21 例、122 步生命周期。

〔观测〕[断线片段](../tools/replay_clip_disconnect.py)在置入后端前交叉检查权限回调的清位偏移和写入器符号。无编码器的后端偏移为 `+0x168`，录像版为 `+0x1668`。两代库各自反置参数均被拒绝。正确配置下，205 条事件在 tick 86581 以 `Disconnected` 收尾，客户端和播放器均已释放。改末条为 `EndingGame` 的合成对照保留时钟句柄，录像清理期间仍独占后端。

§420–422 中 `P` 是含 Unicorn 和 Capstone 的 Python，`PLAYER / VIDEO` 为本轮 Linux 未剥符号的优化普通库和录像库，`OLD / OLD_VIDEO` 为 `0a085bd9` 对应的 `832c1764 / 251c6520` 负对照。没有旧库时去掉旧档选项，不能计入历史对照。断线片段需要冻结回放目录。

```bash
set -e
"$P" -B re/tools/screenshot_lookup.py --check --player "$PLAYER" --player "$VIDEO" --previous "$OLD" --previous "$OLD_VIDEO"
"$P" -B re/tools/video_display.py --check --player "$VIDEO" --previous "$OLD_VIDEO" --negative
"$P" -B re/tools/screenshot_access.py --check --player "$VIDEO"
"$P" -B re/tools/screenshot_lifetime.py --check --player "$VIDEO"
"$P" -B re/tools/replay_clip_disconnect.py --check --player "$PLAYER" --video "$VIDEO"
```

## 423. 函数轨迹的元素类型与所有权

〔观测〕[集合字段检查](../tools/collection_fields.py)沿四份 2.0.60 映像核对不同集合。在两份 Mac 原件中，远端函数事件的两处过滤调用落在同一段机器码，两条 `retain` 符号都写明 `Vec<vector2d::Vector2D<f64>>`。Intel 的调用链是 `0xde810 → 0xd9f50 → 0x13f430`，ARM64 是 `0x9d7e4 → 0x99c4c → 0xa0d80`。两者沿同一份向量头追踪到写入器。Intel 写入器的两处异常清理 `0x13f734`、`0x13f76d` 还共同指向具名的 `Option<Vec<Vector2D<f64>>>` 析构 `0x1337a0`。两份 Mac 的状态析构都从 `FunctionState +72` 取向量，包含键和对齐空隙的桶中位置为 `+80`。

〔观测〕Linux 在 `0x3e2d35` 经槽 `0x9bac98` 调 `0x3c2530`，按照方向交换两个边界地址，择一路调 `0x3cae50`，合流后将向量头传给 `0x456810`。桶宽 120，向量位于桶内 `+80`。写入器先区分 `None` 与空列。有点时，`0x4569b8` 按步长 16 取末点的横坐标和首点的两个坐标，`0x4569e1` 经槽 `0x9bac80` 入队，随后 `0x456a23` 起写回向量头。网络事件仍只有 `owner_id, start_x, start_y, end_x` 四个字段。

〔推断〕Linux 的采样、射击结果、缓存、绘制和嗡鸣沿用 Mac 所见的点类型。正式路径保留结算结果送入函数管理器时的复制，绘制和音频从 `GraphwarFunctionData` 借用切片。生成坐标元组快照的辅助放在[研究与测试会话](../scaffold/live_runtime.rs)，字符串试算入口放在[离线采样器](../scaffold/sampler.rs)。〔未知〕原作者是否写过类型别名。只看 Linux 的 16 字节步长无法区分同布局的二元组和向量。

〔逐位〕按[构建步骤](18-build.md#4-跨平台编译windows-x86_64--android-arm64)把 `windows_path_probe.rs` 链到这批 Windows GNU 玩家库。Wine 同一进程的原版与复原端再次对齐 70 组求值、104 组化简有效字段和 224 条点列。`J03/J08/K01` 仍仅在化简结果的未用字节上不同。原版现跑与历史点列的 7 处差异见 §311。〔观测〕Linux 重跑 §206 的 98 次投递、121 次访问、6 次轨迹调用与 9,659 个裁剪前的点，结算借用跟踪覆盖固定 6 行和变时 1 行。借用跟踪只检查复原端。

下列各节沿用 `P=.reference/venv/bin/python`，`PLAYER` 和 `VIDEO` 为保留符号的普通与录像 Linux 玩家库。`P96` 为同一源码用 rustc 1.96.0 旧式符号构建的普通玩家库，`V96` 另设独立构建目录和 `RUSTFLAGS="-C symbol-mangling-version=v0"`。后者保留泛型实参，适用于按单态化名称定位的检查。

```bash
"$P" -B re/tools/collection_fields.py --check
"$P" -B re/tools/point_array_chain.py check
"$P" -B re/tools/sampler_oracle.py --check
"$P" -B re/tools/server_delivery_trace.py --check
"$P" -B re/tools/result_scope_trace.py --check
"$P" -B re/tools/result_authority_player.py --check --extra --player "$PLAYER"
```

## 424. 障碍销毁队列和坐标读取时机

〔观测〕两份 Mac 原件的 `RefCell<GraphwarObstacleManager>` 析构都将 `+0x28` 交给唯一具名的 `RawTable<(u32, Vec<(Vector2D<f64>, f64)>)>` 析构。Intel 为 `0xaba80`，ARM64 为 `0x7e8e8`。扣除借用字后表在管理器内 `+32`。每次取走一个 tick 的列表，逐项按步长 24 读中心和半径。移除代码各有三个同址名称，扩容各有四个，单个辅助入口不足以判定类型。Linux `0x3f2275` 起按 16、8 字节写入，`0x3f1d80` 调 `0x4863a0` 移除桶内项，`0x3f1dd0` 用坐标地址和半径调用 `0x3f1b30`。〔推断〕Linux 采用上述键和值，换回向量和半径后管理器仍为 80 字节。

〔观测〕[坐标读取探针](../tools/obstacle_argument_order.py)每次从新内存开始。原版排队在读散列种子之后于 `0x3f224b` 取坐标，直接添加和销毁分别在 `0x3f17c3`、`0x3f1b53` 取得锁后于 `0x3f1803`、`0x3f1b93` 读取。旧实现把坐标拆在形参上，三条路径均在入口提前读取。现保留坐标参数，在使用时解构。〔未知〕原版源代码中参数的精确写法。两份 Mac 的销毁调用直接传三个浮点寄存器，Linux 的指针形式也不能据此定为源码借用。

〔逐位〕固定输入和替换输入两种合成条件下，三种操作共六例逐一对齐原版的事件有效字节及队列末项或 600,000 字节掩膜摘要。替换是在模拟器里读种子或取得锁时换一对坐标，独占借用事件队列时再换一次，只用来确定读取次序。旧库 `dec356e8` 的普通、录像和 1.96.0 旧式构建都只反映初值。这个实验不能证明正常游戏里会发生这样的内存改写。`OLD_PLAYER` 取自 `dec356e8`。

〔观测〕[排队与回显](../tools/obstacle_pending_pair.py)在普通、录像和 `V96` 三库各复跑 214 步、4 种异常展开前状态。两种工具链的 `GraphwarGameClient` 析构分别以 `drop_glue`、`drop_in_place` 定位。棋盘内联绘制的矩形迭代指针可驻留寄存器或溢出到栈。两者都要求从同一个指针读取四个坐标，按 16 字节步进，到末尾清长度。普通和录像库的两个方向各核对 7 份像素缓冲及头 512 次追加。内联纹理更新走延迟绑定时，用已占用的缓存槽替身，检查借用、键、签名和最终调用。像素缓冲检查止于提交纹理时。

```bash
"$P" -B re/tools/obstacle_argument_order.py --check --player "$PLAYER" --player "$VIDEO" --player "$P96" --previous "$OLD_PLAYER"
for p in "$PLAYER" "$VIDEO" "$V96"; do
  "$P" -B re/tools/obstacle_pending_pair.py --check --player "$p"
done
"$P" -B re/tools/plane_stack.py --check --player "$PLAYER"
"$P" -B re/tools/obstacle_queue_oracle.py --check --cross --player "$PLAYER"
```

## 425. 聊天消息中的两层元组

〔观测〕Android 2.0.60 的 `0x3aff54` 在 `0x3b01b8` 把准备页 `+320` 交给 `0x3adf40`，其符号包含 `Vec<(u32, (Option<String>, String))>`。Intel Mac `0x41695` 和 ARM64 Mac `0xe3934` 起对同一偏移调用 `0x3f830`、`0xe1c88`。两份 Mac 的 `ready` 第 7 号闭包还分别在 `0x138c85`、`0x115fe4` 调用同元素的具名扩容代码。Linux `0x4d2719` 经 `0x9bbde8` 调 `0x460de0`，`0x4d2724` 起按 56 字节步长写入，`+336` 为长度。

〔推断〕`ChatMessageEntry` 用嵌套元组别名表达。连接号、可选的缓存名、正文分别在 `+0/+8/+32`。观察到相同宽度的自建结构也能保存这些字段，类型取舍依据另外三份映像的符号。〔未知〕原版是否有同名别名。〔观测〕[聊天记录检查](../tools/setup_chat_payload.py)在普通、录像和 `P96` 三库分别核对原版的 24 帧、17 次入队、15 次重绘和 351 次文字追加。名字迟到时可在后续重绘补入，已缓存的名字保留。空名字、无名字、空正文和同帧两条消息分别比较。普通与录像库由 `ready` 捕获订阅闭包，`P96` 直接构造闭包环境。原版和 `P96` 缺少名字时的 `None` 首字为 `0x8000000000000000`，1.99.1 两库为全 1。每份玩家库分别扰动连接号、缓存名和消息内容，均能检出并恢复。引擎函数和显示控件在此处用替身。

〔观测〕[双端房间](../tools/setup_chat_scene.py)在原版和复原端各运行 10 个聊天阶段，再按 6 种离房重进流程核对共 39 个检查点。仅开发库跟踪回调，普通库比较场景结果。`PLAYER_PROJECT` 与 `DEBUG_PROJECT` 指向各自已完成导入的客户端目录。另对照 [76 条操作轨迹](../tools/setup_pair.py)与[房间选项](../tools/setup_options_pair.py)。后者读取服务端报告端口的 `Result<u16, String>`，用 ELF 的 `.comment` 独立选择工具链布局。1.96.0 的成功首字为最高位单独置 1，1.99.1 为全 1。旧式符号缺泛型身份的检查另用 `V96`，不能计为 `P96` 执行通过。

```bash
for p in "$PLAYER" "$VIDEO"; do
  "$P" -B re/tools/setup_chat_payload.py --check --negative --player "$p"
done
"$P" -B re/tools/setup_chat_payload.py --check --negative --player "$P96" --legacy
for p in "$PLAYER" "$VIDEO" "$V96"; do
  "$P" -B re/tools/setup_pair.py --check --player "$p"
  "$P" -B re/tools/setup_options_pair.py --check --player "$p"
done
"$P" -B re/tools/setup_chat_scene.py --check --ui-only --client "$PLAYER_PROJECT"
"$P" -B re/tools/setup_chat_scene.py --check --client "$DEBUG_PROJECT"
```

## 426. Android 档案写入内联后的核验

〔观测〕本轮 Android ARM64 玩家库中，`save` 进入 `finish_write`，后者内联了 `FileAccess::store_string`。[档案检查](../tools/android_profile_pair.py)继续执行到引擎方法调用边界，核对 UTF-8 指针与长度、Scene 表借用及归还、`FileAccess/store_string` 键和签名 `0x8a854628`、对象与文本句柄、最终释放顺序。对独立方法保留原有入口检查。引擎的 UTF-8 构造、方法缓存命中和写入结果用替身。

〔逐位〕以原 Android 库为对照，96 个合成用例中的 21 次实际写入请求共 2,091 个 UTF-8 字节对齐。〔观测〕[故障注入](../tools/android_player_controls.py)覆盖上述内联路径，13 项独立扰动均被拒绝。要求内联时提供仍有独立入口的旧库也会失败。这里使用离线 ARM64 模拟，没有接入实体手机的文件系统。`ARM` 是出现内联的 ARM64 玩家库，`EAGER_ARM` 是保留 0.5.5 预载绑定的对照库。

```bash
"$P" -B re/tools/android_profile_pair.py --check --player "$ARM"
"$P" -B re/tools/android_player_controls.py --player "$ARM" --eager "$EAGER_ARM" --require-inline-store
```

## 427. 电脑玩家管理器的三个订阅和线程闭包

〔观测〕[构造入口检查](../tools/bot_constructor_edges.py)在四份 2.0.60 原件上执行 `GraphwarComputerPlayerManager::new`，保留实际的订阅与写表，替代分配器、线程局部存储和哈希种子。另对两个回调槽传入已失效的弱引用，核对所传方法和事件。表中启动列是从回合方法追到的静态调用，启动实参见 §428。

| 映像 | new | 循环构造调用点 | TurnInfo 回调 → WeakCaller → 方法 | 启动调用点 → 入口 |
|---|---|---|---|---|
| Linux x86_64 | 0x47a720 | 0x47a732 | 0x47a6c0 → 0x3d1850 → 0x479520 | 0x479da4 → 0x438d20 |
| Android ARM64 | 0x4b02a4 | 0x4b02c4 | 0x4b0244 → 0x3d6600 → 0x4af258 | 0x4af978 → 0x48fd60 |
| macOS x86_64 | 0x192450 | 0x192466 | 0x17c320 → 0x6da10 → 0x1913d0 | 0x191c21 → 0x2b7a0 |
| macOS ARM64 | 0x967bc | 0x967dc | 0x82d60 → 0x20c3c → 0x958d8 | 0x95ff0 → 0x145354 |

〔观测〕注册顺序为 Tick、TurnInfo、EntityRemoved，事件键为 0、43、14。三个 8 字节捕获均指向同一 RcBox。登记时强计数 1，弱计数依次 3、4、5，借用字为 −1，构造返回时为 0。两份 Mac 的循环构造目标分别有 3 和 2 个同址别名，调用者、订阅表与具名 `new::{closure#0}` 一致。三个事件闭包属于 `subscribe_to_events_event_handler`。回合方法按 Obstacle、PlanePos、Life、Turn、Function、Team、Mode 顺序取模块，线程闭包属于 `handle_turn_info_event::{closure#2}`。

〔观测〕Linux 新旧普通版、录像版和 Rust 1.96 v0 版均检查具名实例。`f1629654` 在额外的 `register` 下有三种循环构造实例，线程入口嵌套于两层闭包。本次由 `new` 直接构造，在回合方法内组装任务并启动，两个位置各剩一种实例。研究端按管理器弱引用附加测试入口，仅在任务已建好后接管启动，玩家版不编译此入口。〔未知〕闭包编号无法唯一恢复前两个闭包的源码写法，工作线程内部的参数边界仍须另查。

下列 `PLAYER`、`VIDEO` 为保留符号的 Linux 优化库，`OLD` 与 `OLD_VIDEO` 为改动前同配置的库。`V0` 使用 Rust 1.96 和 `-C symbol-mangling-version=v0`。

```bash
P=.reference/venv/bin/python
"$P" re/tools/bot_constructor_edges.py --check --player "$PLAYER" --player "$VIDEO" --player "$V0" --previous "$OLD" --previous "$OLD_VIDEO"
```

## 428. 回放中的电脑玩家回合

〔观测〕[回放与联机检查](../tools/replay_bot_turn.py)沿用 §288 的 77 条事件。Linux `start_client_to_replay`（`0x514f20`）在首个检查点注入前 70 条，其中各有一次移除和回合通知，没有 `BotAdded`。原版和两种当前玩家库在同一个第 18 槽上依次收到 1 次移除、1 次 TurnInfo、120 次 Tick。另构造带地址的客户端，未连接网络。两种客户端登记的回合入口在各自库内相同。直接给空表派发一次回合，弱计数 5 → 6，强计数 1 → 2，独占借用后读表长 0，再反序归还。`f1629654` 普通版和录像版的回放入口只读一次弱计数，首个检查点两次实测均漏掉回合方法。

〔观测〕[记录及注入检查](../tools/replay_bot_events.py)执行 Linux `0x3d5260` 和 Android `0x3d7e3c` 的记录器构造。32 个订阅含 TurnInfo（43），不含 NewBotRequest（9）和 BotAdded（10）。给 Linux 记录端依次送 PlayerInfo、BotAdded、TurnInfo，含开头 GameStateInfo 的缓冲长度为 2、2、3。核对冻结快照的清单、哈希和行数后统计，401 份含两份空文件，103,183 条覆盖上述 32 种事件。381 份共有 1,494 条回合通知，9 和 10 均未出现。185 份含 1,453 条 `bot_0` 至 `bot_5` 皮肤记录，外观不足以认定本地存在机器人。

〔观测〕另将四组合成流交给 Linux 原版 gzip 读取器（`0x3d7950`），逐条经 `0x504500` 序列化，传至另一模拟进程解码后启动回放，核对 `0x3e2830` 的注入序列。每次均登记玩家 7，设置 `bot_3`，再给该玩家的士兵 101 发回合通知。原版和当前两种玩家库均执行回合方法，各组差别如下。

| 额外事件 | 回合前表长 | 到达线程启动入口 |
|---|---:|---:|
| 无 | 0 | 0 |
| 为玩家 8 加机器人 | 1 | 0 |
| 为玩家 7 加机器人再移除 | 0 | 0 |
| 为玩家 7 加机器人 | 1 | 1 |

〔观测〕最后一组在原版 `0x438d20` 截停，返回地址 `0x479da9`，任务偏移 104 的六个字段为 7、101、55、40、5、15。两种旧库的加人和表长一致，四组均未进入回合方法。合成测试没有创建线程，未覆盖真实文件通道、根节点和搜索结果。两端普通录像受上述录制条件约束。

```bash
for t in replay_bot_turn replay_bot_events; do
  "$P" "re/tools/$t.py" --check --player "$PLAYER" --player "$VIDEO" --previous "$OLD" --previous "$OLD_VIDEO"
done
cargo test --offline --test computer_player_truth replay_and_live_clients
```

## 429. 回放跳转、文件释放和双房实跑

〔观测〕[回放跳转](../tools/replay_seek_tail.py)曾把普通版的模式与后端偏移（`+0x204 / +0x168`）写入录像版。现按权限回调和写入器符号共同定位。Linux 原版和录像版从 `+0x1704 / +0x1668` 读这两个字段。只把模式置为 0 时，下一检查点命令仅读模式，玩家 Tick 与游标停在 126、73。恢复为 4 后读后端，进入跳转与注入，到 263、74。新旧共四份玩家库与原版分别核对 5 条序列的 73 个边界。〔未知〕本批均有独立后端帧入口，录像版内联帧路径未另测。

〔观测〕[文件释放检查](../tools/replay_reader_unwind.py)在普通优化库 `c3f41aa6` 的 `load_game` 发现两次 `unreference` 调用。正常释放在 `0x3d0ab3`，异常清理表指向 `0x3d0c48`。第二处 `0x3d0c8f` 属于异常清理，若再次展开则转 `0x3d0dad` 调 `panic_in_cleanup`。保留前者实际命中及注入验证，后者单独核对调用目标。原版及三份玩家库的返回槽均尚未写入，模拟展开先后释放路径、名称、事件数组、文件名。没有向真实引擎触发 panic。

〔观测〕[双房实跑](../tools/bot_opening_scene.py)在隔离网络下每种构建分别与原版配对。开发版的 4 组服务端通知和分配顺序相符，普通和录像优化版各 4 组服务端通知相符。第 4 例从准备页退出时，首房回放条数如下。两个士兵均死亡。按实体和预计时刻核对，多出的条目都是第二次 `LifeInfo(alive=false)`。

| 与原版同场配对的库 | 原版条数 | 复原端条数 | 额外死亡确认数（原版、复原端） |
|---|---:|---:|---|
| 开发 | 158 | 157 | 2、1 |
| 普通 | 156 | 158 | 0、2 |
| 录像 | 158 | 156 | 2、0 |

〔观测〕三轮的第二房均为 142 条。两房都有同 Tick 灰烬事件换序，按[逐条校验与分组规则](../tools/bot_replay_order.py)比较的摘要在各轮相同。〔未知〕没有捕获本次每个网络包抵达与事件泵处理的确切先后，C-28 和 C-29 的历史差异仍按 §290 保留。

```bash
for lib in "$PLAYER" "$VIDEO"; do
  "$P" re/tools/replay_seek_tail.py --check --player "$lib"
  "$P" re/tools/replay_reader_unwind.py --check --player "$lib"
  "$P" re/tools/bot_result_pending.py --check --player "$lib"
  "$P" re/tools/bot_setup_delivery_player.py --check --player "$lib" --live-reference --trace
done
# 在 §255 的仅回环环境执行，变量指向已导入的独立客户端目录。
"$P" re/tools/bot_opening_scene.py --check --client "$DEBUG_DIR"
"$P" re/tools/bot_opening_scene.py --check --wire-only --client "$PLAYER_DIR"
"$P" re/tools/bot_opening_scene.py --check --wire-only --client "$VIDEO_DIR"
```

## 430. 全表复核与历史裁决

〔观测〕将 `63a1ab81` 与新生成的 [Linux 表](../fixtures/global_triage.tsv)按地址逐项对照。13,263 个起点的集合和顺序未变。变动的 176 个起点全部列于[复核表](../fixtures/fde_review.tsv)，其中 30 个为 FDE 入口，146 个在指令中间。25 个改了大类，其余更改归属依据或名称。`implemented` 仍为 559。未增删冻结的 527 行，也未给游戏功能新增完成标记。

| 复核对象 | 个数 | 本次可判范围 |
|---|---:|---|
| clap 命令和参数 | 9 | 取参、装箱值、调试输出和析构 |
| Godot | 13 | 方法、参数、对象和容器的释放 |
| 标准库运行时与排序 | 4 + 6 | 排序含两处指令内部起点 |
| 其余两批指令内部起点 | 14 + 130 | 只能判断分段，父函数仍需独立归属 |

〔观测〕§229 交付的 1,666 条 v3 裁决中，4 条旧名被下节的证据取代。历史表照旧，现行投影保留 1,662 条 `L6-v3-*`，新增 176 条 `L6-sites-*`，净增 172 条。其余 172 条原先分属区域 150、邻接 13、字符串 2、结构 4、行号 3。L6 表示按地址登记过依据，其中仍有推断。整表归类、推定 Rust 类型、证明实际行为是三个独立的问题。

复算需 Linux 原件、上游起点表、归档的 Rust 1.96.0 标准库及对应工具依赖。`fde_review.py` 从原件重新生成 176 行，普通统计命令只在校验列、地址、旧类别和摘要后读取表。四条重叠的 v3 行另逐项核对旧名和证据等七个字段。多一条覆盖、漏一条覆盖或与手工裁决、冻结行冲突均拒绝。

```bash
P=.reference/venv/bin/python
"$P" re/tools/fde_review.py --check --check-global
"$P" re/tools/global_triage.py --self-check
"$P" re/tools/check_evidence_ledgers.py --check --check-docs
"$P" -O re/tools/test_fde_review.py
```

## 431. 命令行参数与 Godot 方法的析构

〔观测〕Linux 的 `0x3b88d6`、`0x3c0966` 对元素按 `0x68` 步进，`0x3c94b6` 的参数定义按 `0x228` 步进。两种 Mac 与 Android 的具名函数、容器及调用点可作旁证。〔推断〕前一条链上 `0x3c9e20` 与 `0x43c9c0` 析构的是 `MatchedArg`。v3 把第一处写成了 `Arg`。`0x8623f0` 更具体地对应 `Arc::drop_slow`。按两个调用方取用的值和失败分支，`0x3edf30`、`0x3ee030` 分别对应 `AnyValue::downcast_into::<u16>` 与 `::<String>`，旧记 `downcast::<T>`。

〔观测〕Godot 方法参数数组的清理沿 `0x3ca6a0` 进入 `0x3c9d10`，前者由 `0x3d0585`、`0x3d078d`、`0x3d0914` 调用。〔推断〕结合具名构建的方法签名收集，后者在此处处理 `MethodParamOrReturnInfo`。分母外 `0x3bb550`、`0x3ca6a0`、`0x4dc0a0` 三个数组析构在 v3 F2 中以 `GString::drop` 作为识别线索，应随之修正解释。历史初筛行仍保留。〔未知〕与属性析构的代码存在同形，`0x502400` 只记到 `PropertyInfo` 族。`0x4db0a0` 虽能归到按钮释放，编译器生成的析构也不能用来证明按钮逻辑已完整。

```bash
P=.reference/venv/bin/python
"$P" re/tools/clap_argument_sites.py --check --check-ledger
"$P" re/tools/godot_drop_sites.py --check
```

## 432. 排序、运行时和指令内部起点

〔观测〕两条排序路径分别经槽 `0x9bd6a0`、`0x9bd6a8` 进入。三种排序函数的关系有两种 Mac 具名构建支持。另用 Rust 1.96 的两个本地构建核对屏蔽相对地址后的指令。〔推断〕各段对应 `ipnsort`、`quicksort`、`heapsort`。这里考察的两处堆排序入口都在主表外。

| 步长 | Linux 前两段 | 后备槽与目标 | 主表中的切段 |
|---|---|---|---|
| 16 B | `0x60d8b0 → 0x60de60` | `0x9bd4c8 → 0x5db8d0` | `0x5db922` 在 `0x5db91f` 的 `movups` 内 |
| 8 B | `0x60d740 → 0x60da70` | `0x9bd4d0 → 0x5dba00` | `0x5dba17` 在 `0x5dba12` 的 `nop` 内 |

〔观测〕原 `struct:G1` 的 `0x8f4710`、`0x8f4850`、`0x905b40`、`0x906ad0`，各自 GOT 槽有 9、47、2、2 次调用。〔推断〕按原子操作、状态地址和标准库对照，依次归为 `ThreadId::new`、通道 `Context::new`、`get_backtrace_style` 和 `backtrace::lock`。

〔观测〕另从 17 个 FDE 的头顺序解码，遇到 24 个内部起点。21 个落在指令中间，其中 7 个已有分段记录。保留另外 3 个对齐标签，单凭 FDE 包含关系不判重。低优先级组另复算 130 个指令内切段，两组与上面 2 处排序合计 146 个。

〔观测〕单独取分母外的 `0x6d5090`，在原件上执行表 `0x975998` 的三个槽，18 例区分只清理、执行后释放和执行后保留。迭代器、队列及分配释放出口使用替身。〔推断〕对应 `tiny_http::Server::from_listener` 嵌套闭包的一次性调用。未运行网络调度或异常展开。

```bash
P=.reference/venv/bin/python
"$P" re/tools/std_fde_edges.py --check --check-global
# PLAYER96 指向带符号的 Rust 1.96 Linux 玩家库。
"$P" re/tools/std_fde_edges.py --check --check-global --player96 "$PLAYER96"
"$P" re/tools/fde_interiors.py --check --check-global
```

## 433. 机器人线程的实参与移除时机

〔观测〕承接 §427–428 的线程启动。[工作线程边界](../tools/bot_worker_boundary.py)在四份 2.0.60 原件中执行线程闭包、工作方法、发送返回判断和失败时的回收循环。下表均为十六进制地址，闭包栏括号内是调用指令。

| 映像 | 闭包（调用）→ 工作方法 | 构造 / 普通 / 微分 | 发送 / 进化器析构 / 发送器析构 |
|---|---|---|---|
| Linux | 438780 (438810) → 47a300 | 51eb90 / 51b440 / 51d080 | 3f27d0 / 47d9f0 / 402c20 |
| Android | 48e8f0 (48e954) → 4afef0 | 415158 / 412900 / 413da0 | 42a868 / 4b42b8 / 435404 |
| macOS x86_64 | 2a220 (2a2bb) → 1920f0 | b7020 / b3ab0 / b5610 | bad40 / 17a240 / c32a0 |
| macOS ARM64 | 143f9c (143ff8) → 9649c | d4cc0 / d2428 / d3958 | d70b0 / 804c8 / debc4 |

〔观测〕构造、搜索、发送和析构入口以探针替代。每份原件交叉两种模式、两个穿障标记与两种发送结果，共八例。普通模式从 `0x47a41e` 调用时，隐藏返回槽和 self 之后依次是玩家、士兵、代数、精英槽数、每槽数量、种群。微分从 `0x47a3d3` 调用，省去每槽数量。两个 Mac 上的具名方法和调用次序支持相同划分。

〔观测〕Linux 普通版、录像版、Rust 1.96 v0 符号版各跑四例。旧版 `63a1ab81` 把 136 B 的具名任务交给带额外随机源类型的实例。现在闭包直接把所需字段传给 `computer_function_thread`，136 B 镜像与人工调度只留在 [离线助手](../scaffold/offline_evolution.rs)。〔未知〕优化后的寄存器与栈位置不能唯一推出原文如何分组参数、是否写了类型别名或有无已消除的参数。

〔观测〕[中途移除](../tools/bot_worker_during.py)在第二次评分时切换栈和线程局部状态，向 Linux `0x47a520` 或对应方法投递一次移除。固定棋盘、随机源和三代预算，每份新库与原件共十种交错，另跑两个单代对照。未启动服务器或依赖真实调度。

- 移除玩家 7 时，原件 `0x48084a → 0x90c7f0` 分离线程，再经 `0x48087a → 0x404df0` 关闭接收器。搜索继续，发送失败。仅移除士兵 101 则仍能发送和回收任务。
- 正常运行中，两种移除的普通结果均为 159 次评分、1,832 个 u32、10 个体，微分为 33 次、601 个 u32、1 个体。两端评分及种群的解码摘要一致。
- 复原端另有卸载保护。移除玩家后开始等待退役线程时，当前代仍会算完，下一次读钟结束搜索。普通、微分分别评分 53、11 次，与单代控制相符。〔未知〕原版在搜索仍未结束时的调度和剩余工作线程的命运。单代对照没有卸载扩展。正常完成后的宿主关闭见 §509–510。

以下各节的 `SO` 是带符号的 Linux 优化库，`OLD` 是 `63a1ab81` 同配置库。普通、录像、Rust 1.96 v0 各跑一轮。原件仍需本地自备。

```bash
P=.reference/venv/bin/python
"$P" re/tools/bot_worker_boundary.py --check --previous "$OLD" --player "$SO"
"$P" re/tools/bot_worker_during.py --check --player "$SO"
```

## 434. 微分搜索的计时起点与每代输入

〔观测〕[入口、读锁与计时](../tools/bot_search_inputs.py)从 Linux 工作方法跑到发送，保留搜索和评分，替代时钟、随机输入与发送。区分评分内部读取与搜索准备阶段读取。两种模式使用工作线程取得的快照。在两个 Mac 架构另按具名调用复查四个方法的先后。

| 模式 | 读起始时钟之前 | 每代通过时间检查后 |
|---|---|---|
| 普通 | 读一次射手位置及队伍 | 按槽取父代，不重复做这两项准备读取 |
| 微分 | `0x51d0c0..0x51d13f` 查当前函数，存在则复制，缺项才补式。已有空式与缺项不同 | `0x51d3c5` 简化，`0x51d45d` 复制原式，然后在 `0x51d478` 和 `0x51d5c5` 读取位置和队伍 |

〔观测〕微分 `0x51d318` 启钟，`0x51d396` 检查。零代和首次已超时时无上述位置与队伍读取。旧版在启钟前一次性读取，省下了代内工作。现由两种搜索分别启钟和读取。按 §433 的三种 Linux 配置分别对照新旧库，每库 19 组，核对读锁、检查点、随机消耗、评分和发送记录。

〔观测〕受控反例 `witness_delay` 给代数上限 3、精英槽 2，未提供原式。种子为 32 个 `0x06`，在重复字节 `00..06` 中取首个能改变发送结果的样本。读钟基准依次为 0、0、25 秒、25 秒加 1 ns。每次搜索准备阶段锁定位置后，把后续时钟加 1 ns。

| 条件 | 实算代数 | 消耗 u32 | 首个发出式的 token 数 |
|---|---:|---:|---:|
| Linux 原件、新库，位置读取计时 | 1 | 71 | 11 |
| 旧库，位置读取发生在启钟前 | 2 | 99 | 4 |

〔观测〕旧库起始钟也加了 1 ns，第二代检查时恰好 25 秒，仍放行。不加这项耗时的 `witness_two` 三方均跑两代，结果一致。另三组微分输入改变随机消耗但发式相同。〔未知〕真实耗时和玩家遇到此差异的频率。人工延时不表示实机锁开销，种子也不代表一般分布。

```bash
"$P" re/tools/bot_search_inputs.py --check --mac --previous "$OLD" --player "$SO"
```

## 435. 候选的生成、复制与扩容

〔观测〕[评分调用点](../tools/bot_score_sites.py)核对 Linux、Android 和两个 Mac 架构的普通五处、微分三处调用，以及评分器末尾整数扩展、浮点转换与结果存储。Linux `0x51b093 / 0x51b098` 按无符号处理穿障点，`0x51b0ad` 按有符号处理净命中，`0x51b111 / 0x51b114` 写入结果的 +16 与 +20。机器指令不能单独证明源码标注的整数类型。

〔观测〕[槽边界](../tools/bot_slot_boundaries.py)在 Linux 原件及 §433 三份玩家库上各查 12 次 BotAdded 派发和 24 个工作线程输入。正常配置普通模式每槽五个。原件 `0x51b829` 先取父代，缺项才补，再判断每槽数量。零个槽与每槽零个个体有区别。后者在缺两项、缺一项、首代丢掉旧式后次代缺一项三个固定种子样本，分别消耗 32、22、22 个 u32，均无评分，发送空种群。微分不传此参数。零值为合成输入，未观察到正常房间产生这种配置。

〔逐位〕[搜索中的内存记录](../tools/bot_population_storage.py)给定相同的快照、时钟与随机流，从工作方法执行至发送入口。16 组共 106 次评分，比较 24 B 评分结果、候选标签与常量载荷。旧库和新库各三个配置的评分及发送有效字段都与 Linux 原件相同。没有把未使用的 token 载荷、指针或空闲槽计入。

〔观测〕在同批样本中，按用例计，旧库各有 12 组候选扩容、13 组发送容量、14 组复制或释放轨迹不同，三列有重叠。新库三列均为零。下表是发送时 Vec 的容量，保留元素数可小于容量。

| 输入 | 原件和新库 | 旧库 |
|---|---:|---:|
| 普通 3 槽 × 2 | 8 | 6 |
| 普通 10 槽 × 5 | 64 | 50 |
| 微分 10 槽、零代或首次超时 | 4 | 1 |

- 普通 `0x51b8c5` 复制旧槽，`0x51b993` 和 `0x51bdd7` 对首个和后续候选各自简化。10×5 样本中根级简化 50 次。粗评 `0x51bc93` 返回后，第一次扩容分配 192 B，评分用的临时式仍存活。
- 微分每代保留原式副本。精评通过，在 `0x51e36c` 复制候选给新胜者，依次释放旧胜者、精评副本、候选原式，返回点为 `0x51e3bb / 0x51e41e / 0x51e44f`。再处理其余候选。`0x51e564` 在发送前简化最终胜者。精评全拒绝则保留原胜者。
- 〔推断〕从空向量逐次追加能重现这些容量和寿命，原文的构造语法未知。

```bash
"$P" re/tools/bot_score_sites.py --check
"$P" re/tools/bot_slot_boundaries.py --check --player "$SO"
"$P" re/tools/bot_population_storage.py --check --previous "$OLD" --player "$SO" --copies
```

## 436. 发送失败与收件后的士兵记忆

〔观测〕[发送尾段](../tools/bot_send_tail.py)从 Linux `0x47a436 → 0x3f27d0` 到调用者返回，以合成栈、通道、引用计数和候选，执行实际发送。关闭接收端时，调用者释放退回结果中的 token 和外层缓冲，再释放进化器和发送器。成功时结果由通道持有。与 §433 截住发送的检查互补。

〔观测〕原件及四份 Linux 优化库各六例通过，另拒绝合计 31 个错误输入。原件和 Rust 1.96 两种符号版以 `1 << 63` 表示成功，Rust 1.99.1 录像版用全 1，普通版直接调用内层无界通道，成功值 2。须按实际调用和返回检查识别。数字随构建改变，不能外推到其他类型的 `Result`。

〔观测〕§443–448 同批复核时，Rust 1.96 两种符号版都从栈顶传递发送器，在栈偏移 16 另存完整判别值。探针执行工作函数入口的三次写入，验证两份判别值与中间的通道指针，再接入发送段。各六例通过，逐一破坏参数、写入和清理指令各拒绝八次。登记表的启动与退出若内联，探针从扩展初始化与反初始化的 Scene 阶段进入。此处验证的是复原端线程管理，原版扩展卸载时的并发行为仍未知。

〔观测〕[Tick 收件](../tools/bot_result_memory.py)顺序喂入九组双候选。第一项分数 12.5、第二项 500，`0x4786c2` 试收后使用第一项。`0x478727 → 0x4ec160` 生成请求文本。保存记忆之后，`0x478cf8` 和 `0x478d31` 先后推入 34、32，随后才等待线程。

| 条件 | Linux 2.0.60 记录 |
|---|---|
| 空表 | `0x478850` 分配首个胜者副本，`0x478908` 插入，`0x43e526` 哈希一次，再申请 372 B |
| 表中有其他士兵 | `0x478756` 先算一次查找哈希，未命中，复制胜者后插入时再次计算 |
| 已记忆同一士兵 | `0x4789b3 / 0x4789dc` 格式化旧式与当前式，先释放当前临时串再释放旧串。必要时在 `0x478b23` 写穿障标志，`0x478b76` 分配新副本，`0x478be6` 释放旧副本 |

〔观测〕3 与 3.0001 显示同为 `3.00`，开启穿障估分。换式后有障碍、零命中、负命中均沿用已开启状态，正命中且无障碍才关闭。旧库事件序列已一致，首次插入和临时串寿命仍有差异。现分开查找和插入，三份新库均按九步检查事件、复制、哈希和释放顺序。

〔观测〕按 §429 再跑开发、普通、录像三种客户端，各四组与原件的服务器通知一致，开发版另核对取号。第一房在原版准备室、原版弹窗、复原端准备室、复原端弹窗四个样本中，额外死亡确认数分别为 `0/0/2/0`、`0/2/2/0`、`0/0/0/0`。第二房均无额外确认。原始灰烬次序仍可能不同。保留 C-28 与 C-29 的证据限制。

```bash
"$P" re/tools/bot_send_tail.py --check --player "$SO"
"$P" re/tools/bot_result_memory.py --check --trace --previous "$OLD" --player "$SO"
```

## 437. 粒子取样与回放读写的编译差异

〔观测〕Linux 原件 `0x4ea690` 调 `0x47f700` 后右移 11 位。重建库可能在 `Standard::sample<f64>` 中转换，也可能从 `Standard::sample<u64>` 取整字、回到构造器才转换。新旧普通版、录像版各出现这两种形式。[粒子探针](../tools/particle_clock.py)按构造器的五个实际调用点定位，检查线程句柄引用计数、缓冲区读取位置和步长。整字返回时，在右移前检查全部 64 位，并核对乘 `2^-53` 之后的浮点位型。

〔观测〕另一次 Linux 普通库比较中，两份构建都直接调用 `next_u64`，`7723dcb2` 的 896 次浮点转换均在强引用计数从 2 减到 1 后，§482 同批库的 896 次均在递减前。只在乘法后要求计数为 1 会误报。探针现在逐次观察客体的句柄释放写入，检查每次取字有且仅有一次 2 到 1 的转换，随后才能重取。对火花样本注入错误释放值会被拒绝。此项只解释优化库指令调度，不能确定作者源码中的具体表达式。

〔逐位〕§433 新旧普通和录像四库各跑 15 组配对、75 次构造、18,200 次组步进。每例 896 个指定字，三个取样点分别调用 352、352、192 次，包含随后回收的爆炸。另九组帧表只执行原件。另起一组客体构造 Spark，96 粒共耗 384 字，覆盖余下两个抖动点。负控移动缓冲区游标、翻转末次抖动的浮点最低位、末粒相位，整字入口再翻转返回值最低位。结论限于指定流、粒子状态和绘制参数。实际熵源和像素未测。

〔观测〕Rust 1.96 传统符号版的 [gzip 写入](../tools/replay_legacy_sites.py)有直接压缩和经 `Write::write_all` 分派两条编译路径。本次库 `0x40d3ce → 0x4b4000 → 0x41b6c0`，非空输入与长度零分别在 `0x41b7b7 / 0x41b8ce` 调用同一个 `run_vec`，错误都转到 `0x41b8e6`。仅在非空输入处注入错误。v0 版 [行解析](../tools/replay_corpus_pair.py)在 `0x427200` 经槽 `0x998208` 载入 `0x431070`，`0x427326` 间接调用，再到解码入口。两种符号版分别查调用关系、错误构造和析构。另按编译器核对未设置的状态值，1.96 为 8，1.99.1 为 255。

〔观测〕每库检查 72 个状态转移、20 个连续动作、3 次错误注入。〔逐位〕20 份 gzip 载荷相同。401 份冻结回放共 103,183 事件。读写后 321 份原文相同，其余 80 份有 101 行数字拼写变化。完整语料与 17 个构造样例分别验收。

```bash
"$P" re/tools/particle_clock.py --check --player "$SO" --full --negative
"$P" re/tools/replay_storage_pair.py --check --player "$SO"
"$P" re/tools/replay_corpus_pair.py --check --player "$SO" --all
```

## 438. 随机词元和切点由谁取样

〔观测〕Linux 的 `0x51be93` 通过槽 `0x9bc288` 调用 `mutate_function`。返回槽之后是模式字节的地址和父代向量的地址。`0x4ee45e` 才读出模式值。下表在四份原件上核对了实参和静态取线程句柄的位置。最后一列按每份映像的调用点计数，循环次数另计。

| FunctionRandomizer 方法 | Linux | Android ARM64 | Mac Intel | Mac ARM | 取句柄位置 |
|---|---|---|---|---|---:|
| `adjust_tokens` | `0x4ee0e0` | `0x447390` | `0x9b650` | `0xc3158` | 2 |
| `mutate_function` | `0x4ee3a0` | `0x4475fc` | `0x9b900` | `0xc33d4` | 1 |
| `mutate_fine_tune` | `0x4ee720` | `0x4478bc` | `0x9bc80` | `0xc3680` | 9 |
| `create_random_region` | `0x4ef020` | `0x448160` | `0x9c550` | `0xc3ef0` | 3 |

〔观测〕Linux `0x4ee4ee / 0x4ee4f6 / 0x4ee7e3` 取两个切点和叶序号。共同目标 `0x502b20` 自取线程句柄，热路径推进两个字，读八字节，递减引用。Mac 双架构的相应目标 `0x86bb0 / 0xb2ac0` 具名 `rand::random::<usize>`。Linux `0x462550` 在微调中有三处调用，Mac `0x195da0 / 0xfaa20` 对应 `ReseedingCore<ChaCha12Core, OsRng>` 的 `generate`。D12 和 A3 的两条调用者改为微调。〔推断〕Linux 的具体泛型名来自跨架构对应关系。仅按单次读数宽度无法区分 `u64` 与 `usize`。

〔观测〕Mac 的四个方法没有显式随机源的类型参数。旧玩家库有研究用的 `Words` 实例，片段替换单独成形。本批普通、录像和 Rust 1.96 v0 三个玩家库都能找到四个对应的方法，按需取单字和下标，正态采样的一次调用共用同一临时句柄。研究中可注入的词流与试验参数留在 `re/scaffold/evolution_trials.rs`。

〔逐位〕固定熵、时钟和棋盘，Linux 原版及这三种配置的新旧库逐次核对句柄上的消耗。普通搜索一代为 178 个句柄、239 个 `u32`，以 `x` 为父代的微调为 5、7，替换为 17、22。微分重采样为 199、264，其中每个句柄消耗 1、2、4、6 字的次数分别为 142、54、2、1。原版四例合计 35 次取下标，每次恰好消耗两个字。未向自然局外推种子。旧库取 `fae72937`，普通和录像均用 1.99.1，另测 1.96.0 的 v0 构建。`--previous` 和 `--player` 可重复。

```bash
"$P" re/tools/randomizer_rng.py --check --negative --previous "$OLD" --player "$SO"
```

## 439. 连续变异时片段的释放顺序

〔观测〕Linux `0x4ee5c9` 调 `0x3be7d0` 收集被切下的部分，`0x3c7630` 处理 `Splice` 析构，`0x4ee5ec` 释放收集结果，`0x4ee61d` 再对父代补齐或截断。这里核对的是下标选定后各向量的生存期，五份映像的分支规则另见 §215。

〔逐位〕Linux 原版与 §438 的三个新库从同一初始状态连续执行 128 次。中途不重置随机源。每次到达微调入口或读取替换模式时均比较刚取出的字、符号位和 `0x168` 字节的合成随机源状态。最终的词元标签、常数有效位、容量和累计字数均相同，共消耗 1,565 个 `u32`。旧库的独立替换入口从已选好分支的状态开始，仅对照其中 56 次。

〔观测〕按缓冲编号和偏移对照分配、移动和释放。72 次微调有 31 次重新分配和 100 次移动。56 次替换包括 5 次空父代、29 次空切口和 22 次非空切口。共 71 次分配、131 次重新分配、49 次移动、70 次释放。51 次收集和析构中，即使切口为空也消费了替换序列。22 个非空删除向量均在补齐前释放。

```bash
"$P" re/tools/splice_order.py --check --negative --previous "$OLD" --player "$SO"
```

## 440. 同一批下行产生多少条死亡记录

〔观测〕§429 的双房实验不能从录制结果反推出每次收件时点。本次固定一条 889 字节的下行，运行四个 Tick 的连接、生命、皮肤和录制路径。只改变分批送达的边界，或在空表内指定散列键，再正常订阅和插入。Linux 原版与 §438 的普通和录像版在 10 组调度中，各步核对收件、分派、上行与录制字段。使用模拟套接字，未指定真实线程交错。

〔观测〕实体 230 和 231 都在第 5 刻到期。Tick 订阅表的 `k0` 取 5 时，连接回调 3 先于生命回调 50。原版在 `0x3e39a4` 发现相同的待办，跳至 `0x3e435e`。取 6 时顺序相反，定时处理已经返回 `0x4540af`，随后下行再次处理死亡并返回 `0x3e443a`。下表只计两条到期死亡以外的记录。士兵表的 `k0` 固定为 36。

| 两条确认首次可读的刻 | 连接先 | 生命先 |
|---|---|---|
| 5、5 | 无 | 第 5 刻两条 |
| 4、5 | 无 | 第 5 刻实体 231 |
| 5、6 | 第 6 刻实体 231 | 第 5 刻实体 230，第 6 刻实体 231 |
| 4、4 | 未测 | 无 |
| 6、6 | 第 6 刻两条 | 未测 |

〔观测〕两条均在第 5 刻可读时，单独将士兵空表的 `k0` 改为 41，死亡条数不变。第 4 刻的灰烬顺序从 `233、234、233、234` 变为 `233、234、234、233`。前两条来自下行（返回 `0x3e2e32`），后两条来自皮肤变更（返回 `0x474318`），受玩家 232 的两位士兵遍历次序影响。

〔未知〕历史 157 条记录中没有这些键和逐次调用时刻。本次仅说明额外一次确认和灰烬换序各自的充分条件。保留 C-28、C-29 的接入与清空输入检查，未给录制器增加去重或排序。

```bash
"$P" re/tools/bot_replay_timing.py --check --player "$SO" --player "$VIDEO"
```

## 441. ARM64 外观按钮的两条构造路径和实体借用

〔观测〕在模拟 Godot 对象上执行原版 Android 的 `ready`（`0x39b42c`）、载入（`0x44ded0`）和刷新（`0x44fe3c`）。本批 ARM64 玩家库（SHA-256 前缀 `2bfa73ce`）将载入分成两条构造路径。非空时 `0x4a9ed8` 调 `new_button` 后查纹理，首字段为空时 `0x4aa9d0` 调同一入口，接着进入 `0x4aa9d4` 的解包失败路径。两处都返回至栈上 `+0xb0`。核对 `insert` 接收者之后单独取容器与条目两个参数对，旧版无接收者的形态分开校验。

〔观测〕14 例在单列引用计数检查后没有其他轨迹差异。另在核对实参后将加载器置空，实际只构造一次，不查纹理也不插入，抵达同一个缺皮肤位置。此人为分支不计入 14 例。没有从模拟调用推导真机像素。

〔观测〕原版实体绘制 `0x4b9430` 的两个释放点指向 `0x4b490c`。本批 `0x45ae44 / 0x45afa0` 指向带 `GraphwarSetupControl` 名字的通用析构 `0x44722c`，两处取得借用的接收者均为 `EntityDrawer`。与同一映像中 `0x45f4cc` 的具名 `InaccessibleGuard::drop` 比较，保留外部目标，仅把函数内跳转换成相对偏移，93 条指令相同。另核对返回槽、借用对象、深度和保存指针的恢复，防止同名或同码掩盖错误接收者。这一项是静态核验。

```bash
"$P" re/tools/android_grid.py --check --player "$ARM"
"$P" re/tools/android_entity_view.py --check --negative --player "$ARM"
"$P" re/tools/android_entity_sites.py --check --negative --player "$ARM"
```

## 442. 计时器的寄存器分配和录像压缩的内联

〔观测〕复查 §434–437 的不同编译产物时，Rust 1.96 下的计时器入口将参数分别保存在 `rbx` 或 `r14`。探针从传入地址追到起始纳秒字段，再确认加载的工作线程锁和原子操作。运行时另查实际地址是否对应 `WORKERS`。截断、基址或字段错误均须失败。

〔观测〕本批 1.96.0 旧式符号库在 `save_game` 内直接构造 gzip 编码器。`0x4184ad / 0x4184bf / 0x41853d` 依次调用头部转换、压缩器及 CRC 构造，`0x4185f1` 在空输入时跳过写入，`0x4187b0` 的首个 `run_vec` 在 `0x418965` 的 `try_finish` 之前。此形态与 v0 共用核验，另保留能直接观测构造调用的路径。非空输入先核对真实缓冲和完整原文，再注入写失败。

〔逐位〕Linux 六份玩家库各测七项录像检查。每份都核对 20 份相同的 gzip 数据并另测三种注错。§437 的三种全语料配置各读写 401 份、103,183 条事件，仍有 321 份原文相同，另 80 份共 101 行数字拼写变化。未把解析成功计作原文一致。

```bash
"$P" re/tools/bot_search_inputs.py --check --player "$SO"
"$P" re/tools/replay_storage_pair.py --check --player "$SO"
"$P" re/tools/replay_corpus_pair.py --check --player "$SO" --all
```

## 443. 函数历史从事件取出士兵编号的时点

〔观测〕在 `corrected_function` 有值的分支，先从事件复制 `owner_id` 作为士兵编号，再取模块、借用士兵表。下表为 2.0.60 的原件，Windows 使用 RVA。借用列是共享计数写入，发布列是历史向量长度写入。

| 平台 | 入口 | 读编号 | 调模块查询 | 借用 | 调复制 | 发布 |
|---|---|---|---|---|---|---|
| Linux x86_64 | `0x3f0e40` | `0x3f0e7b` | `0x3f0e83` | `0x3f0ea9` | `0x3f0f69` | `0x3f0fc2` |
| Windows x86_64 | `0x102230` | `0x10226b` | `0x102272` | `0x102299` | `0x102383` | `0x1023cd` |
| Android arm64 | `0x49d71c` | `0x49d764` | `0x49d76c` | `0x49d798` | `0x49d87c` | `0x49d8b8` |
| Mac Intel | `0x17f530` | `0x17f569` | `0x17f574` | `0x17f59b` | `0x17f679` | `0x17f6cd` |
| Mac ARM | `0x86154` | `0x86198` | `0x861a0` | `0x861c4` | `0x862b0` | `0x862ec` |

〔观测〕Linux 另执行真实回调。旧库 `9c6ebb60` 借表后才读编号。普通、录像与 1.96 v0 的新旧库及原版各调用 16 次，10 次追加、6 次跳过。空串两次照录，8 个非空文本拥有独立缓冲，重复和多字节都保留。长度 0、4、8 时发生增长。借用保持到长度写入后，原版在 `0x3f0fc6` 归还。无修正文本时未读编号，查不到归属时未克隆。5 个漏读和错序负控被拒绝。〔未知〕仅凭内联复制和构造结果不能复原 `FunctionData::new` 的原始签名。

```bash
"$P" re/tools/history_sites.py
"$P" re/tools/history_locks.py --check --negative --previous "$OLD" --player "$SO"
```

## 444. 历史向量和三个引用的释放顺序

〔观测〕Linux `0x469bee` 的 `Any` 表 `0x9584f8` 指向 `0x47c310`，大小为 56，类型查询为 `0x47abe0`。用 `0x3f10a0` 构造，经 `0x455e30` 和 `0x3d3630` 依次送入 `Some("x")`、`Some("")`、`Some("x+y")`、`None`。历史中留下三条 32 字节记录，玩家和士兵编号在 `+24 / +28`。析构时先递减 `RefCell +32 / +40 / +48` 的自身弱引用、队列强引用和容器弱引用，随后才释放 1、3 字节的文本和容量为 4 的 128 字节向量。旧库把向量排在最前析构。复原端改用 Rust 字段布局，声明中将向量列在最后，仍核对对象内的原偏移。

〔观测〕队列最后一个强引用由 `0x47c339` 经槽 `0x9bab38` 调 `0x5248a0`。LSDA 的清理入口 `0x47c3ef` 先清理容器弱引用，随后调用 `0x47d970`。Intel Mac `0x76951 → 0x78a20`、ARM Mac `0x2ac18 → 0x2c908` 具名为 `Vec<function_history_recorder::FunctionData>` 的释放。〔推断〕结合 Linux 的步长、容量和展开路径，修正 F1 表中旧的 `Vec<String>`。这里的 F1 为 `v3_task_f1_hrest_2hop.tsv` 的分母外入口，未改变主表的实现数量。

〔观测〕Linux 原版、两种 Mac 原版及四种 Linux 配置的新旧库各执行 8 例正常析构。除 §443 的三种配置，还测 1.96 旧式符号库。另对原件单测向量，并在 Linux 模拟四次转入清理入口。9 份 Linux 映像均拒绝反序断言，原版拒绝把步长改为 24 的三种负控。未触发真实队列析构异常。

```bash
"$P" re/tools/history_drop.py --check --negative --previous "$OLD" --player "$SO"
```

## 445. 公式行写入面板时三个字符串的生存期

〔观测〕§345 的探针在 `append_function_entry` 入口截取参数。将观测点向内延伸，原版 `0x3d9590` 对当轮和历史的两类行都走以下路径。释放只适用于有缓冲的值。

1. `0x3d96a4` 确认标签类型，在名字后追加冒号与空格。`0x3d96f0` 以 `&String` 追加名字，`0x3d9708` 释放该缓冲，`0x3d9744` 以 `&str` 追加函数前缀。
2. `0x3d9758` 再确认类型，`0x3d9777` 克隆公式，`0x3d979d..0x3d9959` 七次调用 `0x3e7010`，依次给 `+ - * / ^ ( )` 加零宽空格。`0x3d999d` 释放输入，`0x3d99b0` 追加替换结果，`0x3d99c9` 释放结果，`0x3d99f5` 写换行，再弹出四层样式。
3. 调试行 `0x3d94bb / 0x3d94e3` 也分别用 `&String` 和 `&str`，但调试文本在三次弹出样式之后释放。Mac 双架构在 `0x960c0 / 0xbe554` 的公式方法和 `0x95ef0 / 0xbe3a0` 的调试方法中核对了具名调用。

〔逐位〕§443 的三种配置各取新旧两库，与 Linux 原版分别执行 18 帧和一条调试输出，比较面板标志、文字字节与颜色位型。每份有 89 行（当轮 24、历史 65）、358 次写入和 244 次相关释放。〔观测〕旧库全用 `&str`，在第四次弹出样式后才释放公式行的三份文本。新库核对每次借用、复制、写入和释放。12 组负控全部拒绝。合成引擎句柄的路径在更新暂停图标前截停。

〔观测〕单独移除 133 号士兵后，当轮条目消失，原有历史仍按 33 号玩家显示。删除该玩家的名字会隐藏历史，补名后旧条目显示新名字。另用 Godot 的实际标签对照两个录像构建。调试库取调试类型信息。优化库在根帧内分别追踪清屏和处理面板时所取的同一引用，确认独占借用、`Rc +0x18` 对象与 `Rc +0x50` 标签。本批录像库的根字段为 `+0x16c8`。每份对齐 8 个检查点、91 次公式面板调用和 38 次媒体提示调用，后者包含两次录像和一次截图。临时目录和保存时刻单独核验。

```bash
"$P" re/tools/panel_rows.py --check --mac --negative --previous "$OLD" --player "$SO"
"$P" re/tools/play_text_scene.py --check --client "$VIDEO_CLIENT"
```

## 446. 输入框测宽之前和刷新之后的文本

〔观测〕Linux `0x4f1a50` 将引擎字符串转成 Rust 文本，在 `0x4f1b0b` 取 UTF-8 字节长度。非空时 `0x4f1b1f` 释放 Rust 缓冲，`0x4f1b40` 释放引擎字符串，随后 `0x4f1b85 / 0x4f1bc7` 才读控件与视口宽度。Android `0x44a540` 在模拟器中执行 8 例。旧 Linux 玩家库将 Rust 缓冲保留至写入字号之后，新库在同一表达式内取长度。

〔观测〕Linux 的编辑与提交闭包从 `0x9512f8 / 0x951320` 的 `+32` 槽取得。初始士兵归本地或他人各走 12 步，本地路径 11 条请求，旁观路径 5 条。控件已清空、延迟刷新还未执行时，本地提交仍能读到旧缓存。刷新后再提交读到空串。换人后，刷新和提交读取届时的选中者与文本。79 项错误顺序、漏刷和漏释放负控被拒绝。另按 §338 的轨迹比较 73 对帧、每侧 1,140 项观测。〔未知〕这些条件无法定位 C-29 历史样本中具体在哪一次刷新前后提交。

```bash
"$P" re/tools/input_draft_lifetime.py --check --negative --previous "$OLD" --player "$SO"
"$P" re/tools/input_turn_transitions.py --check --player "$SO"
"$P" re/tools/input_signal_lifetime.py --check --player "$SO"
```

## 447. 生命表如何收集全部编号

〔观测〕Mac Intel `0x85480 → 0xe3ff0`、ARM `0x36338 → 0xa3088` 的收集器具名为 `Map<Keys<u32, bool>, GraphwarLifeManager::get_all_entities::{closure#0}>`。Linux `0x453cf1 → 0x3be330`，Android `0x496da0 → 0x3b381c`。复原端按具名实例从键映射出编号。旧库的 `Copied` 也能返回相同的编号。

〔逐位〕用 Linux 原版的哈希例程构造同一份 32 桶表。在相邻的死亡时间表另放一个编号。0、1、2、7、15、16、17、28 项分别取全死、全活和交错，每份映像执行 24 次，258 个编号按访问顺序逐字节相同。读取键时锁仍持有，返回后已解除。覆盖上述四份原件和 §443 的六份复原库。1.99.1 两个新库将收集入口与玩家轮转、士兵轮转及移除所有玩家的三个实例合并，逐个核对具名调用者和直接目标，另有 19 项符号、借用及输出负控。〔未知〕无类型名的映像不能仅凭这些结果区分生成同一循环的源码写法。

```bash
"$P" re/tools/life_id_collector.py --check --negative --previous "$OLD" --player "$SO"
```

## 448. 分配线程结果对象之前的两处清理

〔观测〕Linux 原版扫描 13,426 个 `.text` FDE，同时复核直接调用、GOT、取址与相对重定位。`0x5996df..0x5996f1` 取 `reqwest-internal-sync-runtime` 名字，`0x599791` 调 `0x57a7b0`，失败清理通向 `0x57dd40`。`0x438d20 / 0x439260 / 0x439850 / 0x439e80 / 0x43a460` 五个游戏线程启动实例共用 `0x43cf50`。Linux 1.96 v0 和 Mac 两架的对应调用与命名确认两处接收完整 `ArcInner<Packet<()>>`，包含强弱计数。F1 表修正了后者的接收者，前者在 F2 表。

〔观测〕网络依赖一支在 `0x57a9ae` 起写入两个 1、作用域和空结果，再申请 48 字节、对齐 8。分配失败处理若展开，`0x57ac54` 落地，在 `0x57ac5c` 调用清理。另一层 LSDA 的 `action=5` 是动作表偏移，保护 `0x57dd83..0x57dd88` 中已存的错误载荷析构，不能据此推断正常任务的错误。

〔观测〕Linux 原版、两个版本各两种 1.96 符号构建及两个 Mac 原件各测 20 组作用域与结果清理，合计 140 组。另在五个 Linux 映像各模拟六条分配失败清理，在 Linux 原版模拟四条错误载荷析构异常路径。保留 10 个负控。异常入口、写出错误和终止调用使用替身。未测系统内存耗尽、自然展开或实际唤醒。复算指定 `9c6ebb60` 和本批各自的 1.96 旧式符号库与 v0 库。

```bash
"$P" re/tools/f2_packet.py --check --negative --player "$OLD96" --player "$OLD_V0" \
    --player "$SO96" --player "$SO_V0"
```

## 449. 新连接补发时何时读取表项

〔观测〕在原版的同一线程中，确认队列可以独占、写入独占标志、读取桶内字段、推入消息、归还队列是五步。下表列出 Linux 2.0.60 的写入与读取指令。外观的第一个桶内字段是字符串长度，其余行为键或键值对。

| 管理器 | 写独占位 | 读桶 | 消息 |
|---|---|---|---|
| Player | `0x4551de` | `0x4551e7` | 13 |
| Soldier | `0x4555ee` | `0x4555f7` | 15 |
| Target | `0x4657fe` | `0x465807` | 23 |
| Name | `0x518f97` | `0x518f9f` | 60 |
| Rank | `0x454dfe` | `0x454e07` | 67 |
| EntityEffect | `0x47836e` | `0x478377 / 0x47837a` | 56 |
| Graphics 皮肤 | `0x468e0d` | `0x468e15` | 51 |

〔逐位〕[三种编号补发](../tools/entity_sync_order.py)执行 Linux、Android、两种 Mac 原件的订阅闭包，以及 Windows 的三个方法。每种管理器置入 0、1、2、5、17、28 项，队列尾部跨槽 63 回绕。每个映像 18 次补发共 159 个事件，标签、编号和关联编号一致。下文各组新旧玩家均为 Linux 优化库，每组含 Rust 1.99.1 普通版、录像版和 1.96.0 v0 普通版。旧版为 `d4b9fdc2`。

〔观测〕把每次借出时刻作为取样界线，再跑相同 18 组，只在模拟器里改写该次要发送的桶。旧版已读完字段，发出原值。五个原件和新版都发出改写后的值。正常游戏中没有这样修改只读桶的证据。循环绑定改为引用，构造消息时再取值。各表继续保持原遍历顺序。

〔观测〕[名字和段位](../tools/name_rank_order.py)对 Linux、Android、两种 Mac 原件及上述六库各跑两套 12 步，含空名、嵌入 NUL、更名、零段位、移除段位、重复移除玩家和再次补发。两次删除入口 `0x51904c / 0x454e96` 各读一次事件编号，下一条指令落栈。旧版各读两次。负控删去队列步骤、交换顺序或破坏栈键，共拒绝 18 条。

〔逐位〕[实体特效](../tools/entity_effect_order.py)在 Linux 原件和六库各做 24 次写入、6 次补发、8 次移除，比较 77 条消息的有效字段和各步表内容。〔观测〕移除在 `0x478403` 读事件、`0x478406` 保存编号。六处内联设置均先发布、归还借用、再插表。只有远端处理入口动态执行设置，其余五处核查指令。另有 3 条路径停在 panic 之前，拒绝 10 条错误轨迹。

在仓库根设置 `P=.reference/venv/bin/python`。本节到 §452 的玩家参数均可重复，每个路径指向相应配置的 `libgw2_rebuild.so`。省略玩家参数只运行原件。

```bash
for t in entity_sync_order name_rank_order entity_effect_order appearance_lifetime \
         player_erase position_erase life_erase bot_erase_order; do
    "$P" "re/tools/$t.py" --check --negative \
        --previous "$OLD" --previous "$OLD_VIDEO" --previous "$OLD_V0" \
        --player "$SO" --player "$VIDEO" --player "$SO_V0" || exit 1
done
```

## 450. 外观写入与补发的两种字符串来源

〔观测〕Linux 皮肤设置 `0x468c70` 在 `0x468c83` 检查借用，`0x468c93` 置独占，`0x468ca3 → 0x91e260` 复制，`0x468cde → 0x3d3530` 入队，`0x468ce4` 归还，`0x468d0c` 将传入的原串移进表。脸和帽子分别在 `0x468b60 / 0x468a50`。三处各自复制，研究区按类别选择入口。

〔观测〕补发 `0x468d80` 的三次借出位置为 `0x468e0d / 0x468f4c / 0x46908a`。皮肤先读取长度，`0x468e27` 读编号，非空时 `0x468e35` 读指针，`0x468e62` 复制，`0x468eac` 入队。颜色 `0x4654e0` 借用后读桶的顺序原已相同。〔推断〕设置时 `String::clone`、补发时从 `&str` 取得自有串能重现这两种读取次序，原表达式未能唯一确定。

〔逐位〕[外观和颜色](../tools/appearance_lifetime.py)在五个原件和六库各跑 17 个外观、5 个颜色操作，共 23 条消息的标签、编号、文本字节或 RGB 均同。〔观测〕另核对移入表的指针及容量，RGB 分量读取顺序按架构比较。Android 未核分配器回收。Linux 轨迹删项、重复或交换相邻步骤共拒绝 682 个变体。

〔观测〕颜色 `0x465586`、外观 `0x469246` 从事件取一次编号，外观三表共用一个局部键。只在首次栈复制后替换合成事件中的编号，旧版保留原键，新版和原件都删除原键。本批录像库将删除内联，哈希读取栈键，比较仍使用 EBP 中的副本。探针核对三处比较及命中时寄存器值、桶所属表。没有要求内联后再多一次栈读取。

## 451. 同一次移除在几张表里使用哪一份键

〔观测〕Linux 的 [位置与队伍](../tools/position_erase.py)各有不同的栈键生存期。位置在 `0x3c6b65` 读编号，`0x3c6b79` 取锁，检查中毒后 `0x3c6bae` 写入局部键。`0x3c6bc0 / 0x3c6bd3` 分别传给哈希和删除。队伍在 `0x3c1f52` 尾跳 `0x3c1980`，按值传编号，`0x3c1994` 写栈在 `0x3c19a7` 取锁之前。命中才在锁内发队伍通知，队列忙时已删表。保留原有队伍路径。每库测 8 个位置、11 个队伍用例，含错误标签及中毒，33 个负控均拒绝。失败路径停在 panic 前。

〔观测〕[生命](../tools/life_erase.py)在 `0x454445` 从移除事件读取一次编号，`0x454458` 取锁，`0x45448f` 写栈。`0x4544a0 / 0x4544ae` 查删存活表，`0x4544c3 / 0x4544d6` 查删死亡时刻表，两张表复用同一地址。`0x4544fe` 解锁，`0x45450f` 才读等待表。旧版直接借用消息字段，实测读取 3 至 5 次。复原端将编号与锁内局部键分开。〔逐位〕每个映像的 48 组输入覆盖 4 个编号、两表命中组合和 0、6、23 个等待桶。哈希、控制字节、剩余表项与各桶有效编号序列相同。6 处受控故障被拒绝。

〔观测〕[玩家与靶子](../tools/player_erase.py)分别在 `0x455277 / 0x465883` 取编号。玩家未命中跳过查询。命中后 `0x455306 → 0x3bf230` 收集同连接剩余玩家，非空跳过发布，空才在 `0x455341` 发 `ConnectionRemoved`。构造长度为 0、容量为 4 的收集结果，Linux 原版在 `0x455347` 归还队列，`0x45534b` 读容量，`0x455363` 释放。旧版在借出队列前释放。新版保留收集结果至该作用域结束。正常空结果容量为 0，不能据此认定玩家能听到或看到差异。

〔逐位〕Linux 原件及 §449 六库各做 10 个玩家、6 个靶子用例。哈希、表中剩余键值、收集结果和追加通知的有效字段一致，包含碰撞和队尾回绕。另拒绝 26 个错误轨迹。〔观测〕本批 1.99.1 普通库将靶子删除内联入闭包，在检查弱引用之前预读标签与编号。探针单列此差异。〔未知〕未复现真实锁争用、异常展开或正常对局可见故障。

## 452. 移除电脑玩家时遍历与析构的分界

〔观测〕[移除入口](../tools/bot_erase_order.py)在 Linux `0x47a538` 检查标签，`0x47a544` 看长度，空表返回。非空表 `0x47a551` 读取一次编号，随后 `0x47a554` 取桶控制区，`0x47a572` 取可增长余量。旧版的编号读取被推迟到二者之后。改为从事件取值、扫描时按键值比较。命中时 `0x47a5a4` 已减长度，`0x47a5a9 → 0x480820` 释放元组。

〔逐位〕原件与 §449 六库各测 16 个常规样本，覆盖空表至 28 项，剩余键序列、表头计数和控制字节相同。另 5 次在读取控制区时改写合成事件编号，可以区分读取时机。本项只在析构入口核对参数并模拟返回，真实发送器与任务资源的释放见 §433–436。

〔逐位〕同为 Rust 1.96.0 v0，旧库该入口 404 字节。新版和原版均为 402 字节，其中 4 个相对寻址字段各占 4 字节，覆盖析构调用、两次取址和 panic 调用。剔除这 16 字节后，余下 386 字节相同。〔未知〕无法据此确定原作者的模式匹配写法，也不能外推到整个析构函数。

## 453. Android 外观按钮构造中两处分支的去向

〔观测〕ARM64 原件从 `0x44e020` 调 `0x47f03c`，后者在 `0x47f19c` 调 `0x38ad34`。本批玩家库 `c678ff2f` 在 `0x41f930 / 0x41f934` 为全局锁加载参数，导致构造时的创建调用相对入口为 `+0x160`。`9c6ebb60`、`d4b9fdc2` 所测库的调用在 `+0x158`。旧探针仅凭宿主方法是否独立选择偏移，误读为另一条指令。

〔观测〕[网格探针](../tools/android_grid.py)在构造方法体内查找唯一创建调用，核对编辑器及工具类判断、汇合位置、两个参数、空指针分支和失败标记。三份库各复跑 14 组，与原件所测结果相同。[故障注入](../tools/android_grid_controls.py)逐库改写 14 处指令并两次破坏返回位置，48 次均拒绝。本项只在 ARM64 模拟器内执行，未启动设备。

```bash
"$P" re/tools/android_grid.py --check --player "$ARM"
"$P" re/tools/android_grid_controls.py --check --player "$ARM" \
    --player "$ARM_OLD" --player "$ARM_EARLIER"
```

## 454. 本机玩家收到资料请求前后的队列和引用

〔观测〕[本机资料探针](../tools/local_profile_queue.py)在 Linux 2.0.60 运行客户端构造器 `0x517690`，取 22 个模块的注册表并实际分派消息。三条本机订阅各捕获 8 字节弱引用。此前玩家库还编进了为离线读档准备的 24 字节回调，含额外的对象和虚表。正常客户端没有走这条分支。现把替换读档和本机事件模型留给研究及测试。以下各节对照的前版为 `a7b69f38`，新旧各取 Linux Rust 1.99.1 普通、录像及 1.96.0 v0 普通三种优化库。

〔逐位〕每份库均跑 16 批 22 条 PlayerInfo。10 次查询电脑管理器，7 组资料共 35 条请求。逐条核对 28 个字符串的有效字节、容量与长度及 7 组三字段段位。20 次非空复制均在入队前独立分配，出队至释放沿用各自地址。分派记录规范化后 SHA-256 为 `a26e59587d2dc9055704c08a29648dcdb0cfc559c37a9b90e4d4a193de571e10`。地址不在跨映像比较内。

〔观测〕7 次打开中安排一次失败，6 次解析包括超出 u32 的关卡号。保存值和预览值刻意不同。配置、引擎字符串和文件接口由探针提供，实际运行本机回调、电脑表查询和关卡解析。纯 Rust 的房间所有权测试在正式玩家配置下不带资料，避免在未初始化 Godot 时调用 FileAccess。这个入口只检验房间和本机编号，不用于证明资料提交。

〔观测〕[客户端及播放器释放](../tools/participant_drop.py)从 `0x5215a0` 进入 `0x47cdf0`。先减自指弱引用、队列强引用和容器弱引用，再释放本机 ID 向量，最后减配置强引用。直接释放最后强引用走 `0x525710`。前版向量先于自指释放，新版两路与原件相同。另查时钟、空和非空回放、交换检查点，未见相应偏差。未规定散列表内模块间的相对释放顺序。

## 455. 两种房间列表传给 Godot 的参数

〔观测〕[房间行及 Join 探针](../tools/lan_join_pair.py)执行 Linux `0x4f8e80 / 0x4f90b0` 等入口。每库 23 个帧和回调样本。Global 在 `0x4f98b6` 写参数首字 0，`0x4f98dd` 调 `0x8aeff0`。前版首字 1 并指向临时 Node。新版把行直接传给 `add_child`，两条分支均传首字 0 和两个内联句柄字。未运行目录服务。探针还逐处破坏查找顺序、发送内容、返回地址和子节点参数，四处均检出。

〔观测〕房名和人数分别从 `0x4f9e16 / 0x4fa045`、`0x4fb2a4 / 0x4fb4d3` 调 `0x3ec130`，由 `0x3ec149` 读 String 的指针和长度。房名借自桶，人数另分配两个空格和十进制串再拼接。取 u32 最大值时容量为 2、12、24，前版为 8、16。写标签前释放十进制串，四个图标之后、归还末次纹理借用之前释放人数串。两路分别在 `0x4fa84b / 0x4fa855` 和 `0x4fbcf1 / 0x4fbcfb`。

〔观测〕`0x3ba3e0` 依次释放基类、行表、发送端和接收端。前版先关两端。新版保留 112 字节布局和字段偏移，按所见次序析构。无界面快照和目录读取助手的玩家库仍走这两条真实分支。〔推断〕字段声明可据析构次序约束，原作者如何表达上转型仍不唯一。

## 456. 移除后的轮转和回合时限的第二次读取

〔逐位〕[移除及轮转](../tools/turn_removal_order.py)对每库两种模式共跑 14 次实体移除通知、14 次轮转、25 次士兵游标更新及生命检查、12 次当前名单和出场查询。含初始化、输入与负控中的直接 `call_0`，顺序模式 51 条、同时模式 60 条序列化事件与 Linux 原件相同。包括零号公告、计时回绕和无限时保留旧截止值。移除通知自身不承担立即换人。

〔观测〕`next_turn` 在 `0x4644a1` 第二次取锁，限时分支在 `0x464519 / 0x464521` 写入标志与截止 tick，无限时在 `0x4645f1` 只清标志。`0x464539` 借出事件队列，`0x46454c` 读取标志的低字节，仅在非零时由 `0x464557` 读截止 tick。`0x46457a` 发布标签 49，归还队列后才释放回合锁。

〔逐位〕模拟器在持锁期间、队列借出时写入下列两字。前版保留先前算出的值，三份新库均再次读取。此项与上段正常序列分开计。

| 标志 | 截止 tick | 原件和新版发出 | 前版发出 |
|---|---|---|---|
| `0x100` | `0x12345678` | 0 | `0x839` |
| 2 | `0x12345678` | `0x12345678` | 0 |
| 1 | `0x89abcdef` | `0x89abcdef` | `0xf43` |

〔未知〕没有正常游戏操作能在该持锁窗口写入这些测试值的证据。正常序列未观察到倒计时偏差。

## 457. 回放按钮捕获和页面本体的两次析构

〔观测〕[按钮闭包](../tools/replay_capture_pair.py)从 Linux 表 `0x95f150` 找到独立析构 `0x4da260`、消费入口 `0x4d9140`、可重复入口 `0x4c69a0` 和发送 `0x3f7770`。每份库跑 12 例。在最后一个发送端消失、接收端已销毁时，先释放文件名缓冲，再扣发送端计数，最后回收通道。前版先释放通道，最后才释放名字。保留接收端、更换调用方式及转入清理片段都能区分先后。发送失败时照常销毁未送达事件，未发现此处需要对结果解包。负控分别颠倒释放预期、抹去错误载荷长度。

〔观测〕[控制器最后强引用](../tools/replay_screen_drop.py)的五处入口如下。自指弱引用先减，随后释放读取器的游戏表、行向量、待处理回放、发送端，再减隐式弱引用。前版先关发送端，待处理回放也早于行向量。新旧 Linux 玩家各 12 例、154 项观测。轮换来宾队列及颠倒顺序均可区分。

| 原件 | 入口 | 样本 | 观测 |
|---|---|---:|---:|
| Linux | `0x524ca0` | 12 | 154 |
| Android | `0x41c9dc` | 6 | 71 |
| Windows | `0x1801444a0` | 6 | 71 |
| macOS Intel | `0x84580` | 6 | 71 |
| macOS ARM64 | `0x354b8` | 6 | 71 |

〔推断〕默认 Rust 布局下，捕获结构先声明文件名也可保留 40 字节和文件名偏移 16。控制器仍为 160 字节，外层 Rc 块 184 字节。〔未知〕两处引擎句柄的确切声明位置、原稿是否直接捕获两个局部变量。未从普通析构推定引擎对象的释放策略。

## 458. 回放录制器的事件向量与换行

〔观测〕[录制器析构](../tools/recorder_drop.py)跟踪 Linux `0x958518` 表首项 `0x47bfc0`。`0x47bfd8 / 0x47bfe8 / 0x47c024` 依次减自指弱引用、队列强引用和容器弱引用。`0x47c05d` 按 80 字节步长正序释放事件，最后 `0x47c08d` 回收向量。Android `0x4b2864`、macOS Intel `0x76570` 和 ARM64 `0x2a7a0` 顺序相同。录制器内存大小 56，事件向量在偏移 0。前版最先释放向量，新版把向量声明在三项引用之后，保留原来的物理偏移。

〔观测〕四份原件各跑 8 组普通析构和 4 组独立向量。Linux 另按异常表做 8 次受控转移。队列释放点 `0x47bff2` 进入 `0x47c0a2` 后，先清容器弱引用，再从 `0x47c0b4` 调独立向量 `0x47d820`。首项已开始析构时，余项清理从下一项开始。将步长改为零会重复释放，探针拒绝。这里没有制造真实进程的内存耗尽或完整异常展开。

〔观测〕[单行文本](../tools/recorder_text.py)在 Linux `0x3d5a70` 复制，`0x3d5a92` 写 LF，`0x3d5ab3` 释放临时行。前版在写 LF 前释放，新版把每行保留到循环体末尾。〔逐位〕五行输入的 556 字节明文和 153 字节 gzip 在此次样本均相同。仅看最终文件不能判定单行寿命。

以下命令复核 §454–458。`PLAYER` 和 `OLD` 分别为本批与前版保留符号的 Linux 玩家库。普通、录像和 1.96 v0 可追加同名实参。

```bash
P=.reference/venv/bin/python
for t in local_profile_queue participant_drop lan_join_pair turn_removal_order \
         replay_capture_pair recorder_drop recorder_text
do
    "$P" -B "re/tools/$t.py" --check --negative --player "$PLAYER" --previous "$OLD" || exit 1
done
"$P" -B re/tools/replay_screen_drop.py --check --negative --cross \
    --player "$PLAYER" --previous "$OLD"
```

## 459. 选关长度提前读取的反例与回放帧探针

〔观测〕§421 的正常按钮和权限样本不足以约束选关名的两个字。本批普通优化库（SHA-256 `03fcda2ad82417a4a8d69beb84439896e24104a98706a382c431f3175d5decbb`）在 `0x3ce595` 判空，`0x3ce5a2` 取长度，`0x3ce5a9 / 0x3ce5b8` 进入启服和连接，`0x3ce5dc` 才取地址。Linux 原件在第三次借出后才取这两个字。向启动或连接替身写入另一份仍存活的 `level_19` 时，原来选中的 `level_2` 留下长度 7，实际参数为 `level_1`。稳定输入和空选仍相同。

〔观测〕[根节点命令探针](../tools/root_command_scope.py)把前版正常读法与上述分开读取明确分组，各跑 4 次选关和 8 次透传。`--split-level` 要求重现反例。长度超过目标缓冲区时先失败，避免读取超出所分配字符串的字节。〔未知〕未在真实界面观察到这种替换，不能推论玩家会开错关卡。

```bash
"$P" -B re/tools/root_command_scope.py --check --player "$OLD" --split-level "$PLAYER"
```

〔观测〕在录像库复跑[片段退出](../tools/replay_clip_exit_scene.py)时，状态、空标签、回放模式和写入器读取会在不同分支重新取出根节点。先按两张有符号跳表恢复分支，再沿每条入边回溯至同一栈槽，拒绝寄存器被改写、未知目标和截断跳表。两段实际片段分别观察 19 帧和 61 帧。合成[反例](../tools/test_replay_clip_exit_scene.py)只检验识别器。音频、节点查找、录像读写和机器人发送的探针也分别核验了内联调用、旧式符号和寄存器暂存位置，未据此新增原版行为结论。

## 460. 开始关卡时取出关卡名和后端

〔观测〕[按钮探针](../tools/level_key_sites.py)分别运行 2.0.60 的 Linux、Windows x64、Android arm64、macOS Intel 与 Apple Silicon 机器码。Linux 在 `0x3b2b24` 只判断根对象 `+0xb0` 的空值标记。之后三次独占借用后端，分别于 `0x3b2b5c / 0x3b2b84 / 0x3b2bba` 启动房间、连接本机、交付关卡。指针和长度直到第三次借用成功才在 `0x3b2bac / 0x3b2bb3` 载入。复原端现把判空与最后的借用分开，正式启动服务端时不再传研究用关卡参数。

〔逐位〕每份原件和六份 Linux 复原库各跑 7 例，覆盖未选、空串、稳定键、在启动或连接时换长短键、两次更换并传入多字节文字。逐例检查调用顺序、客体内指针、长度和 UTF-8 字节，单独回填旧指针或旧长度的两个负控均检出。[调用范围探针](../tools/root_command_scope.py)以 `--split-level` 指向 `c84f3060` 普通库，仍能重现 §459 的两次早读。新普通库两次均传完整新键。

〔观测〕本节至 §465 的三种常规构建为 Rust 1.99.1 普通、录像和 Rust 1.96.0 v0 普通。另三份从相同源码额外指定 `-C lto=off -C codegen-units=256`，以便执行常规构建里被内联的独立方法。对照只替换调用边界处的后端工作。下列命令的 `P` 为安装研究依赖的 Python，`PLAYER`、`VIDEO`、`SEPARATE` 分别指向未剥离的普通、录像和保留入口的 Linux 库，`OLD` 为同型号前版。普通参数也可传入 1.96 v0 构建。

```bash
"$P" -B re/tools/level_key_sites.py --check --negative --player "$PLAYER" --video "$VIDEO" --player "$SEPARATE"
"$P" -B re/tools/root_command_scope.py --check --player "$PLAYER" --split-level "$OLD"
```

〔观测〕仅在两次替身返回前还分别改写根节点保存的后端时，五份原件依次用 A、B、C。两份常规普通库为 A、B、B，标准录像和另外三份库均为 A、A、A。该项仍有差异，不能从键一致推出整个分支一致。〔未知〕没有在真实界面观察到这种对象替换。未为这一实验强制插入额外的内存读取。见 [C-33](CONFLICTS.md)。

## 461. 本机和远端连接如何替换客户端

〔观测〕[连接探针](../tools/backend_connect_paths.py)从 Linux `0x515590 / 0x5159a0` 及另四份原件的同名方法进入，分别检查缺服务、无端口、正常本机、订阅时替换或清空客户端、远端 IPv4 和 IPv6。缺服务直接返回，取不到端口才取时钟并为 46 字节报错文字单独分配空间。两条路径都保留旧客户端和房名。

〔观测〕成功时两入口各自构造客户端并装入录制器。Linux 在 `0x515666 / 0x515a1d` 调连接时旧客户端还在，随后若有旧值便在 `0x5156b4 / 0x515a6e` 释放，覆盖客户端槽再重新订阅。本机另设默认房名，`0x515768` 重读槽。此时槽空则无请求，换人则用新队列。借出队列后才复制 13 字节房名，`0x5157e4` 投递标签 22。远端不走该设置。

〔逐位〕标准录像库和三份保留入口的库各核对 7 路。两种远端地址转交构造器时保留原指针及 32 个字节，包括 IPv6 的非零 flowinfo 和 scope ID。本机地址只比定义字段。四份库的连接与释放错序负控均被拒绝。常规普通库中本机连接已内联，本节的完整入口检查不计入这两份库。实际网络、操作系统连接结果与工作线程时序不在此次模拟内。

〔推断〕Mac 双架构的 Rust v0 名字显示两方法无泛型实参，调用者未消费成功标志。正式路径分开构造、安装录制器和连接，返回单元值。诊断版还需知道是否连过本机，连接替身和布尔标记留在研究层。地址在客户端构造前已经确定，当前按值传入 `SocketAddr`，仅凭机器码的间接传参不能唯一确定原源码中的引用写法。

```bash
"$P" -B re/tools/backend_connect_paths.py --check --player "$VIDEO" --player "$SEPARATE"
```

## 462. 建关前先等谁

〔观测〕[等待探针](../tools/setup_wait.py)在五份原件中执行后端建关和等待。Linux `0x5147b0` 先读服务端标志，再看客户端首字。任一端缺失便返回。macOS arm64 在无服务端时也可载入客户端首字。两端俱在则先等玩家，再交给服务端，即使此时已无服务端发送者也要先等。

〔观测〕Linux `0x516fd0` 每轮重新取连接管理器，有连接号后检查玩家归属表的值。仅玩家键同号不够，连接号 0 和 `u32::MAX` 均可命中。未满足时先还可变借用，保留管理器强引用，处理一帧，睡眠 1 ms，再重新查询。即使刚处理的帧已让玩家到齐也会先睡一次。初次就绪则不处理也不睡。正式路径直接调处理方法和睡眠，测试仍可替换两项。

〔逐位〕空串和含内嵌 NUL 的 `关卡\x00X` 各自在发送入口核对长度、容量和全部字节，非空输入使用新缓冲。发送替身以错误返回原串，调用者未取成功标志。〔推断〕服务端 `setup_level` 选用单元返回，忽略发送错误。此处只涉及服务端控制通道。

五份原件和三份保留入口的库各执行 12 个等待案例、6 个建关案例。三份常规构建各执行 12 个等待案例，建关方法内联，仅静态核实调用点，不记作执行 6 例。`--require-setup` 要求独立入口。颠倒读取顺序及在客体内改成 1,000,001 ns 睡眠、取消服务端缺失分支均应失败。

```bash
"$P" -B re/tools/setup_wait.py --check --player "$PLAYER"
"$P" -B re/tools/setup_wait.py --check --require-setup --player "$SEPARATE"
"$P" -B re/tools/setup_wait.py --negative
"$P" -B re/tools/setup_wait.py --mutant sleep --player "$SEPARATE"
"$P" -B re/tools/setup_wait.py --mutant server --player "$SEPARATE"
```

## 463. 服务器换槽中的两个清理入口

〔观测〕[服务端安装探针](../tools/server_install.py)从 Linux 按钮进入。`0x3b3612` 经 `0x9baa88` 到 `0x5148a0`。先构造临时服务端，`0x5148c2` 对它调用启动方法，待返回后才检查旧槽。若有旧值，在 `0x51493c` 原地析构，随后把临时对象移入后端 `[+0x60,+0xe0)`。这里保留既有实现。

〔逐位〕原件、前后三种常规构建共 7 份，各 15 路。端口分别未指定、指定 0 和 65535，每种覆盖空槽及有旧值时正常启动、启动中断，以及有旧值时旧析构中断。以 128 字节标记替代启动结果。启动中断走 `0x5149e3`，回收临时对象，原槽字节不变。正常路径和旧析构中断路径均写满且只写一次新值，后者经 `0x514992` 后继续展开。每份另拒绝 3 个反例。

〔观测〕异常路径根据 FDE 和 LSDA 在调用点转入原清理代码，到 `_Unwind_Resume` 为止。没有触发真实系统异常、启动工作线程或执行出错的旧析构函数，不能据此确认新端口已经可用或旧线程已经退出。

```bash
"$P" -B re/tools/server_install.py --check --player "$OLD" --player "$PLAYER"
```

## 464. 房主控制通道传递哪些字节

〔逐位〕[收发探针](../tools/server_command_channel.py)从五份原件的后端建关入口各送入 `level_1`、`raw_中文`、空串、`关卡\x00X`（内含 NUL）、`name_α`、`reset_modes` 和 `stop`。逐项检查发送与接收后的三字字符串、非空缓冲的地址及字节。共 35 次发送、35 次接收，每份再取一次空队列。逐一改坏首槽容量、长度或状态共 15 次，以及一次换成反向通道，均被拒绝。

〔观测〕Linux 与 Android 运行原件建立三对通道，Windows 与两份 Mac 在模拟器内使用人工初始化的空队列，五份均执行原收发代码。Linux 另从 `0x438830` 进入 `0x4500c0`，在 `0x451c95` 核对接收者身份，取回 7 条消息再取空。此处观察的是进入分派前的接收，不能据此推断收到 `stop` 之后的真实运行状态。

〔推断〕Mac 双架构中 `String` 和 `graphwar_game_server::RxTxData` 的发送、非阻塞接收及两端析构逐对同址。模块归属和调用者支持房主正向用 `RxTxData`、按钮用 `String`。〔未知〕这些地址不能唯一确定源码的包装方式或反向负载。此处没有据此给反向通道改类型。

```bash
"$P" -B re/tools/server_command_channel.py --check --negative
```

## 465. 启动回放时传入的端点与第一个检查点

〔观测〕[回放安装探针](../tools/replay_launch.py)从 Linux `0x514f20`、Android `0x4072b0`、Windows `0x18012ef60`、Mac Intel `0x30cf0` 和 Apple Silicon `0x1491ec` 进入。先构造客户端再构造回放。需要替换时先在原槽释放旧客户端并安装新值，再以同样顺序替换回放。重新订阅后 Linux `0x515041 / 0x515046` 依次检查回放和客户端，然后才进入首个检查点。正式路径使用该顺序，其他跳转方法未据此改变。

〔逐位〕客户端构造参数的地址、端口、flowinfo、scope ID 合起来为 `[::1]:0`，排除填充。配置沿用原槽指针，强引用由 2 增至 3，弱计数保持 7。`c84f3060` 三份库在构造器边界传入 `None`，之后才补地址。新三份库直接给出相同有效字段。该端点用于构造回放客户端，不表示启动了本机连接。

〔观测〕每份各跑 7 例，先覆盖两个旧槽的四种组合，再在重订阅替身中分别清空客户端、回放或两者。五份原件在回放缺失时都到 `src/graphwar_backend.rs:173:37`，仅客户端缺失时到 `173:99`，两者都空时只到前者。新三份库顺序相同，行列为 `279:14 / 280:57`。前三份库先查客户端且静默返回。测试在失败入口停止，未证明界面中可达。五份原件和三份新库各拒绝 5 项改写，旧三份库各拒绝 4 项。

```bash
"$P" -B re/tools/replay_launch.py --check --negative --previous "$OLD" --player "$PLAYER"
```

## 466. 核对退出和内联路径

〔观测〕Linux Godot 4.7.2（SHA-256 前缀 `8d106cbe6144`）一次无窗口自测打印 783/783 后未退出，取样后终止，记失败。主线程从 `0x3afbe7a` 等待 `AudioDriverDummy` 结束。音频线程在 `AudioStreamGeneratorPlayback` 重采样回填循环，三次有效快照中步长均为 `0x8000000000000000`。〔未知〕缺少步长计算当时的输入。后来读到的资源模式及速率不能用于反推。两次重跑分别通过 24 项独立检查和 783 条自测，均正常退出。见 [C-34](CONFLICTS.md)。

[整端验收](../tools/self_audit_live.py)现在要求引擎按时正常退出。导入与整端自测分别限 300 秒，每个独立脚本限 120 秒，超时保留已收输出并返回 124。反例中，即使输出有完整通过标记也要拒绝。这些限时只用于测试。

〔逐位〕[嗡鸣输入探针](../tools/audio_humm_inputs.py)使用 Linux 原件和新三份库。固定激活 tick 100、当前 101、可写 4 帧，仅改变 214 点中的第 28、29 点（从 0 计）。每帧按 `29.x, 29.y, 28.y, 28.x` 读四个 f64。正弦段、竖直段、重复点和过大纵坐标（`1e40`）四案逐项比对相位与左右声道位型。后两案的声道样本均为 `0xffc00000`，相位分别为 `0xffc00000 / 0x7f800000`。四案均设 16 kHz 和 0.1 秒缓冲，三份库各拒绝 5 处单比特改写。这里以替身接收 Godot 调用，不能解释退出等待。

〔观测〕[队伍事件](../tools/team_queue_pair.py)在 Rust 1.96 v0 本次优化库中定位到三个内联入队点，按锁、队列借用、栈上实参和两条缓冲分支检查。前后三种常规构建各与原件对照 279 次操作、13 个失败控制和两种失效订阅，310 条事件中含 228 条补发。[移除探针](../tools/position_erase.py)同时核对所选分支的首个读取。[回放尾段](../tools/replay_seek_tail.py)沿根节点保存点、目录处理调用及汇合后的归还指令定位，避免把其他分支的归还当作终点。五条时间线共 73 个边界，按编译器分别核对空时钟标记。

```bash
"$P" -B re/tools/audio_humm_inputs.py --check --player "$PLAYER"
"$P" -B re/tools/team_queue_pair.py --check --player "$PLAYER"
"$P" -B re/tools/position_erase.py --check --negative --player "$PLAYER"
"$P" -B re/tools/replay_seek_tail.py --check --player "$PLAYER"
```

## 467. 计时标签的三条路径

〔观测〕[计时探针](../tools/panel_clock.py)从 Linux `GraphwarPlayScreenControl::process`（`0x3dcbb0`）进入，截取第一、二次 Tick 查询之间的操作。Android arm64 `0x3e1ea0` 的三个调用点顺序相同。两份原件为 2.0.60。Godot 接口由替身接收，下面是传入标签的文字和实参。

| 条件 | Linux | Android | 文字与寿命 |
|---|---|---|---|
| 有截止时刻 | `0x3dcead → 0x3ec130` | `0x3e20f0 → 0x42008c` | 分钟和秒分两次格式化，分钟后加冒号，再拼秒。Linux 在 `0x3dce7a` 释放秒串，然后检查控件类型，传 `&String`。 |
| 无截止，有回合上限 | `0x3dcfb1 → 0x3ec130` | `0x3e21c0 → 0x42008c` | 剩余回合数做饱和减法，宽度至少 5，居中。先格式化再检查控件类型，传 `&String`。 |
| 两者都无 | `0x3dcff9 → 0x3ec410` | `0x3e2200 → 0x420388` | 直接传含五个空格的 `&str`，Linux 地址 `0x1bf8bb`。不分配临时字符串。 |

〔观测〕Linux 无截止时才取 GameState。`0x3dcf1c` 检查借用，`0x3dcf26` 读 `+0xe0` 的 4 字节标记，有上限时再读 `+0xe4` 和 `+0x130` 两个 4 字节值。调用标签时没有借用未还，所取管理器仍有强引用。设完后依次释放文字（如有）、GameState（如有）、Turn、Tick。

〔逐位〕Linux 原件与三份新库各用 16 条回放输入与 28 个受控边界，逐次比较文字字节、时钟和阶段标记。35 次倒计时、4 次剩余回合、5 次空白。截止 220、当前 161 时显示 `00:00`，到 220 和 221 仍显示相同文字。有限时即使截止值是 0 也显示 `00:00`，无限时即使保留旧非零值仍可显示剩余回合。最大 tick 跨度显示 `1193046:28`。此处未测输入指令能否赶在截止前送达。

〔观测〕前版 `7a9090be` 普通、录像和 1.96 v0 普通三库的 44 条文字也相同，但统一走 `&str`，另有提前读字段和少一次格式化的差异。五个中间构建仍能被借用写入或标记宽度检查拒绝。最终把读上限和已走回合放进一次借用，把格式化放在检查控件前。两种工具链下这三份优化库均符合原件的访问顺序。离线 `format_timer_label` 留在研究区，不能用其测试代替正式路径。〔未知〕源码表达式的唯一写法与其他优化选项下的指令选择。

以下 `P` 指研究环境的 Python，`PLAYER`、`OLD` 分别为同一构建方式的新旧 Linux 库。每份新库各拒绝 456 个记录删项、44 个参数类型对调、35 个秒串改写、5 次空白地址替换、39 次提前释放。[面板探针](../tools/hud_panel_lifetime.py)另在 8 组共 48 个配对帧检查面板文字和操作，含预置共 50 次计时标签调用，均为 `&String`。这组没覆盖空白路径。

```bash
"$P" -B re/tools/panel_clock.py --check --negative --player "$PLAYER"
"$P" -B re/tools/panel_clock.py --check --previous "$OLD"
"$P" -B re/tools/hud_panel_lifetime.py --check --require-timer-string --player "$PLAYER"
```

## 468. 玩家名输入框与商店按钮

〔观测〕[名字初始化](../tools/showcase_ready.py)从 Linux `PlayerShowcase::ready`（`0x4e6480`）执行。第一次找到输入框后，保持配置借用，`0x4e6649` 将名字的地址和字节长度直接交给 `0x3ed260`。释放借用和这份强引用后，`0x4e66e3` 再查一次。先在 `0x4e672b` 创建回调，再在 `0x4e6741` 检查输入框类型，最后在 `0x4e675c` 连接信号。Android `0x440a6c` 传地址和长度，Mac Intel `0x129d81` 与 Apple Silicon `0x16bd14` 均调用具名 `LineEdit::set_text::<&str>`。

〔观测〕Linux 原件和前后三种库各跑 5 种名字、2 个连接返回值。两次查找分别交给不同的模拟控件。旧库先转成 `GString`，又在创建回调前检查第二个控件。新库两处均与原件同序，30 项记录删改和对调被检出。[展示页生命周期](../tools/showcase_lifetime.py)另在每份上跑 2 次初始化、14 次刷新、3 次名字修改、38 次绘制，核对保存调用、重绘及 4 个脱离场景树的失败路径。此处没有写真实档案。1.96 的借用归还替身成功标记为 3，新工具链为 `0xffffffff`。

〔观测〕[商店输入](../tools/shop_text.py)另有明确的字符串转换。Linux `0x4f57d0` 内三组按钮分别在 `0x4f5b5c / 0x4f61d6 / 0x4f689f` 经 `0x9ba9b0` 调 `0x896310`，原件 15、15、27 条共 57 个选择项。Android 和双架构 Mac 均能定位三个转换点。新三份库逐项检查图标设置、展开、鼠标、滚动、绑定、转换、旧值销毁和借用归还，保留该处转成 `GString` 的实现。

```bash
"$P" -B re/tools/showcase_ready.py --check --negative --player "$PLAYER" --previous "$OLD"
"$P" -B re/tools/showcase_lifetime.py --check --player "$PLAYER" --previous-gstrings "$OLD"
"$P" -B re/tools/shop_text.py --check --player "$PLAYER"
```

## 469. 房间聊天的三个文字实参

〔观测〕[房间文字调用点](../tools/setup_text_sites.py)核对 Linux、Android 和两种 Mac 的名字、房名、聊天与地址标签。Linux `0x4d5704 → 0x3eb2f0` 按 `&String` 添加名字前缀。`0x4d5783 / 0x4d57ab → 0x3eb5d0` 分别按 `&str` 添加正文和换行。Android 对应 `0x4d1f80 / 0x4d1fe8 / 0x4d200c`，两种 Mac 均保留具名实参类型。前版三次都先转为 `GString`，当前分别传格式化结果、正文切片和换行字面量。

〔逐位〕[聊天载荷](../tools/setup_chat_payload.py)对前后各四份 Linux 库（含另一个 1.96 旧式符号构建）分别重放 24 帧，17 条入队、15 次重绘，逐次核对 351 次追加的文字和类型。旧库文字相同，须以旧参数形态单列。每份各拒绝连接号、缓存名和正文改写。1.96 旧式符号路径使用模拟闭包捕获，不能证明该版真实注册。另在新三份常规库对照[队伍行](../tools/setup_row_handles.py)的 60 + 12 帧，分别为 11,260 和 1,738 条观察记录。

〔观测〕在隔离回环中用[聊天场景](../tools/setup_chat_scene.py)和[行操作场景](../tools/setup_entry_scene.py)对照 Linux 原版、开发版、普通版和录像版。三组各 10 个聊天阶段，6 种重入序列共 39 阶段，另有 9 个房间状态、4 个不同行、17 帧操作与握手和一条完整时钟请求。开发版有内部记录，聊天 9 次回调或更新共 50 次调用，行操作 14 次状态变化共 548 次调用。另两种只核对界面和报文。

```bash
"$P" -B re/tools/setup_text_sites.py --check --player "$PLAYER" --previous "$OLD"
"$P" -B re/tools/setup_chat_payload.py --check --negative --player "$PLAYER"
"$P" -B re/tools/setup_chat_payload.py --check --negative --previous-gstrings --player "$OLD"
"$P" -B re/tools/setup_row_handles.py --check --player "$PLAYER"
"$P" -B re/tools/setup_chat_scene.py --check --client "$DEBUG_CLIENT"
"$P" -B re/tools/setup_entry_scene.py --check --ui-only --client "$PLAYER_CLIENT"
```

## 470. 函数输入和偏移标签的文字实参

〔观测〕[调用点](../tools/input_text_sites.py)核对 2.0.60 的 Linux、Windows、Android arm64 及两个 macOS 切片。下面列 Linux 的调用指令和落点。两份 Mac 的符号保留实参类型，另外三份对照 setter 内的转换调用。这里只讨论 Rust 调用者传入什么，绑定内部仍可转换为引擎字符串。

| 调用者 | 调用点 | 目标 | 实参 |
|---|---|---|---|
| `GraphwarFunctionInput::process` | `0x4fdbe6 / 0x4fdc6f / 0x4fde06 / 0x4fe085` | `0x3ed260` | `&str`，清空时长度为零 |
| `force_update_cb`，微分模式或缺位置、队伍 | `0x4f2a40` | `0x3ec410` | `&str`，单个空格 |
| `force_update_cb`，正常偏移 | `0x4f2bee` | `0x3ec130` | `&String` |

〔观测〕[设置顺序](../tools/input_setter_order.py)在 Linux 原件、优化普通版、录像版和 Rust 1.96 v0 普通版各跑 4 个回合输入和 2 个偏移样例。查询新函数为 `y+π`、旧文字为 `stay` 时，先释放用于比较的 Rust 字符串和读取到的引擎字符串，把查询所得缓冲区直接传给控件，排队重绘，释放查询结果，再禁用编辑。查不到函数时直接清空，中间不读现有文字。

〔观测〕第二队位于 `(2, 5)`，输入 `x`，偏移标签收到 `" + 7.000 "`。Linux `0x4f28dc` 生成的去空格串 `+7.000` 在设置后才释放（`0x4f2c08`），随后释放标签串（`0x4f2c26`）。动态识别去空格串用这份样本的内容前缀，指针来源另核对原件指令。旧版 `a9dc5dea` 三库在设置之前已释放去空格串，且额外创建、销毁临时 `GString`。现在让格式化结果在设置处保持有效，独立返回字符串的帮助函数仅供研究模型使用。

〔观测〕[信号与缓存](../tools/input_signal_lifetime.py)每库另核对 14 次初始回合、7 次同回合编辑、4 次标签更新、3 帧缓存、6 帧模式及 2 次缺根节点。把旧三库作为现版输入，两项检查分别拒绝。以上测试用控件替身。Godot 4.7.2 开发版在独立回环另跑房间输入和长文本对照。

复跑 §470–472 时，`P` 指向有 Capstone、Unicorn 的 Python，`L` 指向带符号的 Linux 优化库，`D` 是导入过开发库的 Godot 工程，`B` 是导入过 `L` 的玩家工程。旧库可选，用 `OLD` 指向对应构建。场景脚本需要本地原版、自备素材和独立回环。

```bash
"$P" re/tools/input_text_sites.py --check
"$P" re/tools/input_setter_order.py --check --player "$L" --trace
"$P" re/tools/input_signal_lifetime.py --check --player "$L"
"$P" re/tools/input_room_live.py --check --client "$D"
"$P" re/tools/input_room_long.py --check --client "$D"
```

## 471. 实体名标签从实例化到插表

〔观测〕[五份原件](../tools/entity_label_sites.py)的 `get_entity_name_label` 在 `push_outline_color` 后构造带首尾空格的 `String`，以 `&String` 传给 `append_text`。Linux `0x4bab77` 申请 1 字节，先写 `0x20`，拼入名字，再添一个空格，`0x4bac3b → 0x3eb2f0` 进入追加。后续依次为三次 `pop`、挂到场景树（`0x4bacee`）、插表（`0x4bad42`）、释放文字（`0x4bad78`）、解除场景引用（`0x4bada6`）。另四份只核静态站点。

〔逐位〕[标签探针](../tools/entity_label_lifetime.py)在 Linux 原件及 §470 三库各跑 12 帧，命中已有标签 1 次，新建或重建 11 次。核对追加的 UTF-8 字节、长度、容量和在原地址释放的布局。五个单字母名字的容量均为 8。空名、6 字节、7 字节、`雪☃☁`、含零字节的 3 字节名字、带空格的 36 字节名字，容量依次为 8、8、16、20、8、74。

〔观测〕替身收到文字后跟踪表长。释放文字和解除场景引用时表里已有 1 项。旧三库的显示字节相同，但场景在追加之前已解除引用，文字在第一次 `pop` 前已释放，且多一次显式引擎字符串转换。把旧库传给 `--player` 会报错，传给 `--previous-gstring` 可查这组旧次序。删步骤、改表长、改实参类型及容量，在原件和新三库的记录中各有 176 个反例被拒绝。这里只能确定所见次序和布局，不能从中确定原始局部变量名。

〔观测〕另用[精灵探针](../tools/entity_sprite_lifetime.py)分别按事件和批次送入 30 次 `process`，各有 294、274 项观测，分别挂入并排队释放 27、26 个节点。开发版引擎场景另对 4 次 `process` 的 6 个位置比对 384 项，交叉与轮流模式各绘 3 次，每次取 5 个位置，分别对上 174、159 项。排队释放不能确定引擎实际销毁时刻。

```bash
"$P" re/tools/entity_label_sites.py --check
"$P" re/tools/entity_label_lifetime.py --check --player "$L"
"$P" re/tools/entity_sprite_lifetime.py --check --player "$L"
"$P" re/tools/entity_process_scene.py --check --client "$D"
"$P" re/tools/entity_ring_scene.py --check --client "$D"
```

## 472. 回放行的三个字符串和场景引用

〔观测〕[调用点](../tools/replay_text_sites.py)覆盖 §470 五份原件。Linux `0x4c6f40` 内回放名、房名依次在 `0x4c7e97`、`0x4c7f45` 写入标签，回合上限存在时 `0x4c8936` 写入按钮，均传 `&String`。Windows 的对应指令为 `0x1801770d8 / 0x18017718a / 0x180177b7e`，两种控件均调用 `0x180cc8180` 转换。Windows 的输入与回放检查各拒绝 11 个改调用的反例，分别拒绝 8、7 个错名。Windows 只核指令、符号和条件释放点，没有运行这些分支。

〔逐位〕[行生命周期](../tools/replay_row_lifetime.py)使用合成文件名 `123`、回放名 `1970-01-01 00:02:03`、房名 `game`，有上限时写 `5`。Linux 原件与 §470 三库各 12 例、406 项观测。对正常写入的文字核对字节、长度、容量，在同一次执行中另核对应指针和释放布局。Godot 的查询与写入由替身接收。

〔观测〕Linux 在 `0x4c894b` 释放回合数的临时串，在 `0x4c8970 / 0x4c8990 / 0x4c89b0` 依次释放文件名、回放名和房名，最后才在 `0x4c89f5` 解除场景引用。旧三库的三处设置各多一次显式 `GString` 转换，场景先于三个字段释放。现由 `drop(info)` 固定字段释放位置，原作者的具体写法未知。把旧三库传作 `--player` 均遭拒绝。另在原件和新三库删改事件共 56 次，改原件的三个文字样本各一次，均被拒绝。

〔观测〕引擎实跑开发版、普通版和录像版，替换与不替换文件两条路径每版各 21 份快照。两个优化版分别在 64×64 观察到 14 次尺寸和可见性信号，恢复 1600×900 后继续播放。

```bash
"$P" re/tools/replay_text_sites.py --check
"$P" re/tools/replay_row_lifetime.py --check --player "$L"
"$P" re/tools/replay_rows_scene.py --check --client "$D"
"$P" re/tools/replay_rows_scene.py --check --client "$B" --player --release --check-narrow
```

检查 `a9dc5dea` 的旧次序，给 `input_setter_order.py` 加 `--previous "$OLD"`，给 `entity_label_lifetime.py` 加 `--previous-gstring "$OLD"`。`input_signal_lifetime.py` 单独用 `--previous-gstrings --player "$OLD"`，`replay_row_lifetime.py` 单独用 `--previous-gstrings "$OLD"`。

## 473. 绘制探针的时钟和可变借用

〔观测〕Linux 原件 `0x519537` 判断 `Option<Instant>` 的空值，比较偏移 40 处的 32 位数与十亿。Rust 1.96.0 的两种符号格式都如此，1.99.1 两份库比较 `0xffffffff`。原探针对所有复原库都填后一个值，在 1.96 v0 误入另一条路径，最终停在 `getenv`。现在按库内编译器标记选择编码，再核实客户端真实构造值。不能把这次停机归因于游戏读取环境变量。

〔观测〕曲线另有一次旧替身把释放成功编码写错。原件 `0x9ba7e8 → 0x8ca920` 的成功路径 `0x8caa3b / 0x8caa43` 清除计数，写入 3。1.96 v0 同样写 3，1.99.1 写全 1。[曲线探针](../tools/function_draw_reveal.py)现在只替代取得轴节点的绑定，双方都执行真实的 `decrement_mut`。每帧只借用一次，结束时检查 32 字节借用状态全零。

〔观测〕§470 三库每库[待机环](../tools/ring_draw_lifetime.py)两模式共 104 帧，456 段弧、306 枚箭头。曲线每种时钟各 497 帧，追加 4,207 次、曲线头 2,088 次、排队释放 7 次。另对两工具三库各倒置一次时钟编码，四次跳过释放，10 次均被拒绝。1.96 旧符号格式缺少这里按 v0 名字查找的取号符号，两项绘制只做静态检查。

```bash
"$P" re/tools/ring_draw_lifetime.py --check --negative --player "$L"
"$P" re/tools/function_draw_reveal.py --check --player "$L"
```

同批另核对两个编译差异。

- 〔观测〕[断线](../tools/disconnect_phase.py)在 1.96 v0 用被调用者保存的寄存器跨过一次调用，再把根句柄写到栈上。空客户端路径用 8 表示空阶段，1.99.1 用 255。按实际比较、重载和栈槽定位，§470 三库各 238 例均对上原件。`0a085bd9` 普通与录像两库各有 35 个转换未写回两个空服务槽。旧版和新版各自核对设置标签时的实际实参，不再要求现版一定保留 `Label::set_text::<&GString>` 符号。
- 〔观测〕[截图](../tools/screenshot_lifetime.py)在本次 1.96 旧符号格式库中内联了 `Image::save_png`，方法表入口有七个同名实例。现在只取保存路径中唯一的调用目标，核对返回地址、场景缓存的独占借用、类名、方法名和方法哈希。两种 1.96 构建都通过 21 例、122 步、22 次 PNG 保存调用和 19 次到期刷新。另用 `screenshot_access.py` 复查旧符号库的 9 帧，写入和调用次序相同，读取序列 9 帧仍有差异。这里没有执行 PNG 编码。

```bash
"$P" re/tools/disconnect_phase.py --check --player "$L"
"$P" re/tools/screenshot_lifetime.py --check --player "$L"
"$P" re/tools/screenshot_access.py --check --player "$L"
```

## 474. 实录报错与爆炸三角形的独立重现

〔观测〕本次 `live_replay_check.py --require-snapshot` 首轮录制出现两次 `Invalid polygon data, triangulation failed`，即使输出了就绪标记也判失败。同条件另跑两次通过，均加载 390 行。〔未知〕首次错误的顶点没有保留，无法确认是哪次绘制。严格检查仍只准许首次扫描缺少回放目录的预期错误。

〔观测〕取另一次运行中第八关（`level_7`）的十个爆炸中心，各重复十二次，制成 120 组的合成回放。复原端不替换随机源和粒子，在 tick 3 的 7,680 个三角形中看到一次引擎拒绝，位于 `EffectDrawer::draw` 内，第 7,546 次提交、组 521、粒子下标 57。以下复跑固定这一例的中心与粒子偏移，不能据此估算随机出错率。

〔逐位〕在[§176 的引擎探针](../tools/effect_scene.py)另设一帧，出错粒子前后各放一个对照。Linux 原件与开发版三角形共 18 个单精度坐标位型一致。两端都只拒绝第二个。Godot 4.7.2 下，按引擎单精度次序复算有向面积为 0，减去尖端坐标后为 `2.382288221269846e-5`。〔观测〕引擎返回的三角形索引数相应从 0 变为 3。§176 的五个三角形、30 个坐标、两条诊断也再次对上。平移只用于实验，不改玩家绘制。

```bash
"$P" re/tools/effect_scene.py --check --client "$D"
"$P" re/tools/effect_process_scene.py --check --client "$D"
"$P" re/tools/live_replay_check.py --client "$D" --require-snapshot
```

## 475. 房间行何时读取人数

〔观测〕Linux 2.0.60 的 `GraphwarLanVBox::process`（`0x4f90b0`）有两条目录更新路径。两处 `Label::set_text` 都传 `&String`。房名直接借用目录项开头的字符串。人数标签两侧各有两个空格。下表给调用或读写指令地址，[探针](../tools/vbox_text.py)的 `--trace` 在调用处记录返回地址，在读写处记录指令地址。

| 来源 | 设房名 | 分配 2 字节 / 写 `0x2020` / 读人数 | 释放数字串 | 设人数 | 释放带空格串 |
|---|---|---|---|---|---|
| LAN | `0x4fb2a4` | `0x4fb33e / 0x4fb350 / 0x4fb36c` | `0x4fb4a4` | `0x4fb4d3` | `0x4fbcf1` |
| Global | `0x4f9e16` | `0x4f9eb0 / 0x4f9ec2 / 0x4f9ede` | `0x4fa016` | `0x4fa045` | `0x4fa84b` |

〔逐位〕Linux 原件和普通、录像、1.96 v0 三库各跑 28 帧，比较 240 个事件并另查每帧一次前缀写入。24 个常规样例覆盖 0、十进制位数边界和 `u32::MAX`。名字包括空串、Unicode、嵌入 NUL、带空格及长串。房名与人数字节、人数缓冲区容量相同。〔观测〕数字串在设置前释放。含空格的结果到四个纹理解除引用后才释放，此时加载器仍有一份共享借用。

〔观测〕原版先向分配器申请两字节，写好空格才读 `GameInfo +56` 的四字节人数。旧版 `6422cce3` 先读人数再传给单独的格式化函数。两种来源各加两帧，在首次分配时把模拟输入从 0 改成最大值或反向改写。原版和新三库四次都显示改写后的值，旧三库仍显示改写前的值。现在让调用处直接拼接，独立格式化函数只供离线模型使用。〔未知〕实际玩家进程能否在该点观察到同步改写。此实验只检验取值时点。

〔观测〕另外三库各通过 12 帧 464 项房间更新观察、23 组加入按钮和行回调。每库在 Godot 4.7.2 用本地公告另比 18 份快照，均连接到更新后的端口。直接返回或重新收到同来源公告时复用原行，切换来源后不复用。开发版可见测试元数据，两份玩家版均没有。没有接触公共目录服务器。

## 476. 大厅借用与内联绘制检查

〔观测〕[大厅探针](../tools/lobby_owner.py)保留引擎绑定替身，开始时设置一次可变借用，释放时执行双方真实的 `BorrowState::decrement_mut`（Linux 原件 `0x9ba7e8 → 0x8ca920`）。每次再绑定、按钮按下和调用结束时检查状态归零。先前的替身为 1.96 v0 写入了 1.99 的成功编码，误走错误处理。原件和 §475 三库各 24 次构造与销毁、112 次有效点击、32 次所有者失效后的点击。去掉前缀写入记录的 8 个反例和残留借用的 4 个反例均被拒绝。

〔观测〕本次 1.96 v0 还保留 `Line2D` 构造和 `FunctionDrawer::draw` 入口，绘制内却有独立内联的 `upcast_ref` 类型检查。从 `0x4853f5` 经重定位槽 `0x997220` 到 `ensure_object_alive`（`0x89fd60`），再进入线程检查。原探针把是否拦截该引擎调用与另外两个入口是否内联绑在一起，导致模拟进到 `Thread::new`。现在三种形态都核对所到达的引擎边界。改实例编号、类名长度、操作名长度分别被拒绝。§473 两种时钟与绘制计数在 §475 新旧各三库复算一致。

复跑用 §470 的环境。`L` 可换成三份库各自的路径，`OLD` 是对应旧库。实景用三个工程分别跑，`lan_output_scene.py` 对两份玩家版另加 `--player`。

```bash
"$P" re/tools/vbox_text.py --check --trace --player "$L" --previous "$OLD"
"$P" re/tools/lan_join_pair.py --check --negative --player "$L"
for name in vbox_update lobby_owner lobby_tabs lobby_reentry lan_tick_return function_draw_reveal; do
    "$P" "re/tools/$name.py" --check --player "$L"
done
"$P" re/tools/lan_output_scene.py --check --client "$D"
"$P" re/tools/lobby_reentry_scene.py --check --client "$D"
```

## 477. 发射时先借队列还是先读编号

〔观测〕[发射探针](../tools/fire_queue_order.py)从 `fire_functions` 的第一条指令开始，接管 `add_event`，停在待发列表长度清零处。状态先改为 `CalculatingResults`，发布标签 30、状态 3。随后每项先将队列独占借用计数从 0 写成全 1，再读编号，发布标签 33，独立归还借用。见 §299 的事件发布位置。

| 2.0.60 | 入口 | 写独占借用 | 读编号 |
|---|---|---|---|
| Linux x86_64 | `0x470eb0` | `0x470f69` | `0x470f71` |
| Android arm64 | `0x4a7160` | `0x4a71e4` | `0x4a71e8` |
| Windows x86_64 | `0x1800564e0` | `0x180056589` | `0x180056591` |
| macOS x86_64 | `0x181790` | `0x181846` | `0x181852` |
| macOS arm64 | `0x880d8` | `0x88164` | `0x88168` |

〔逐位〕限截获的标签、状态、编号、计数、清空后的长度和原缓冲指针。空列、`[0]`、`[1,7,1,4294967295]` 均按原序发出。第四例用 `[2,0,2,4294967295]`，每次为标签 33 记录独占借用时，探针在客体内存中反转当项 32 位。上述五件与 2.0.53、54、57 的六个 Mac 切片均发送反转后的值。每件四例共 52 步。

〔观测〕`2000e902` 在循环头按值解构，六份复原库都先读旧编号。现改为循环内保留引用，构造事件时取值。Rust 1.99.1 Linux 普通、录像，1.96.0 Linux 普通的 legacy、v0 两种符号构建，以及 Windows GNU 与 Android arm64 两份交叉构建均通过前述对照。互换新旧判据的 12 次均在读序处拒绝。交叉构建也用模拟器运行。〔未知〕原作者的确切写法。人为改内存只用于区分两条指令的次序，普通样本没有观察到发射值改变，清空后的求解另见 §166。

`L` 和 `OLD` 分别指新旧库。`--history` 还需要三个历史 Mac 样本。

```bash
"$P" -B re/tools/fire_queue_order.py --check --history --trace --player "$L" --previous "$OLD"
```

## 478. 移除事件的内联路径和断开原因的空值

- 〔观测〕[队伍移除](../tools/position_erase.py)在 Linux 原件 `0x3c1980` 先经 `0x47dec0` 散列，再调 `0x486890` 删除。`2000e902` 和 §477 两批的普通、录像库均保留删除函数符号，队伍路径却已内联。普通版 `0x4c6b97` 读控制组、`0x4c6bc7` 以 `r14d` 比较桶键、`0x4c6c53` 减长度。检查实际散列、控制组读宽、键、行和出口，和发布事件是否内联分开判。原件与四批共 12 份复原库各跑位置 8 例、队伍 11 例。上述四份内联库各拒绝 21 个队伍反例，含在比较前翻转寄存器键的一位。
- 〔观测〕[士兵移除](../tools/soldier_removal_entry.py)中，录像库的内联订阅回调从 `0x4d5de0` 开始，`0x4d5e08` 将强计数读到 `rdx`。此前另两份普通库读到 `rsi`。三份都要求同寄存器零测试、条件跳转和唯一加载点，动态核对弱引用、事件地址和标签后再验证 `retain`，各 11 例。错寄存器、错分支和双命中均被拒绝。
- 〔逐位〕[状态探针](../tools/state_scope_player.py)按独立的编译器标识校验 `+168` 断开原因的空值首字。Linux 原件及 1.96 v0 库为 `0x8000000000000000`，1.99.1 两库为 `0xffffffffffffffff`。三库各 13 例含 4 个受控失败入口，把编译器分类颠倒均被拒绝。事件发布另核 §299 的 17 组位置、12 个标签。

本次复算的四批是 `d4b9fdc2`、`6422cce3`、`2000e902` 和 §477，各取 Linux 普通、录像和 1.96 v0 普通版。`PRE` 为 `d4b9fdc2`，`L` 为另外三批之一。士兵和状态检查用 §477 三库。

```bash
"$P" -B re/tools/position_erase.py --check --negative --player "$L" --previous "$PRE"
"$P" -B re/tools/soldier_removal_entry.py --check --player "$L"
"$P" -B re/tools/state_scope_player.py --check --player "$L"
"$P" -B re/tools/state_emit_locations.py --check --player "$L"
```

## 479. 发射前如何取出函数原文

〔观测〕在 §477 清空待发列表之后，[回合探针](../tools/fire_correction_order.py)继续跟到 `calculate_shot_results` 调用前。模拟 Linux 两个连接和 22 个模块，记录回合向量、字符串分配和释放、7 个管理器的借用变化、写回实参。`0x471014` 取出本回合的士兵，按所得顺序逐个处理。位置和队伍先查，队伍借用在 `0x471126` 已归还。

- 〔观测〕`0x471173 → 0x4565f0` 取 `Option<String>`，缺失时取空串。`0x4711e0` 经 `0x9ba8f0 → 0x91e260` 再复制一次，非空时 `0x471200` 释放第一份缓冲，`0x471206` 归还函数管理器的共享借用。`0x471229` 才借出模式。两处写回都把第二份原文交给 `set_function`。
- 〔观测〕普通模式缺队伍或位置时跳过写回，微分模式直接以同一原文作两项文本。包含交换回合顺序、没有当前士兵、缺原文、空串、不完整表达式和半径变化共 13 例。每份现行库和原件均为 621 步，其中读取和再复制各 22 次，写回 20 次，进入校正 13 次。`d73e8012` 三库各 580 步，少 22 次复制和 19 次释放。交换新旧判据的六次全部拒绝。
- 〔逐位〕上述 20 组编号、原文、校正文本字节在原件与新旧各三库均一致。〔推断〕在借用表达式内对缺省后的值调用 `clone` 可恢复这段顺序。〔未知〕原作者的具体表达式。这里没有执行后续求解器。

〔观测〕同一流程在构造求解器时还有六处 `get_data`。修正[跨平台表](../fixtures/cross_platform_helpers.tsv)中的行号时查出此前函数、障碍、位置三项分别错指队伍、生命、回合。现在依据同一条语句中 `get_module_wk` 的类型和所属文件中的别名核对，三组互换的反例均被拒绝。仅校正复原端落点，原方法名的推断等级不变。

## 480. 校正与偏移文字收到的完整位置

〔观测〕五份 2.0.60 切片的两个调用方都从可选位置取 24 字节。发射先调用 `calculate_corrected_function`，再用同一个位置指针调用 `calculate_function_offset_str`。输入框直接调用后者。表中前三列是调用指令，后两列是实际读取指令。

| 平台 | 发射 → 校正 | 校正 → 偏移 | 输入 → 偏移 | x | y |
|---|---|---|---|---|---|
| Linux | `0x4712db` | `0x3c5d9a` | `0x4f28a6` | `0x3c6003` | `0x3c602f` |
| Windows | `0x1800568bf` | `0x1801205a7` | `0x180036734` | `0x18012080f` | `0x180120840` |
| Android | `0x4a7458` | `0x3b7ae0` | `0x44b1bc` | `0x3b7cfc` | `0x3b7d24` |
| Mac x86_64 | `0x181bb4` | `0xe1e21` | `0x9cf36` | `0xe205b` | `0xe208c` |
| Mac arm64 | `0x883d4` | `0x9fe6c` | `0xc479c` | `0xa0088` | `0xa00b0` |

〔逐位〕Linux 在 `0x471295..0x4712a9` 和 `0x4f2870..0x4f2889` 复制位置。§479 在普通模式的校正入口核对 x、y、半径的全部位，返回前在位置参数中只读到前 16 字节。输入框另跑半径 0.5 与 2.75、普通与微分两种模式，只有普通模式走一次偏移，标签分别为 `" + 7.000 "` 和一个空格。原件与新三库都传入所给半径，旧三库只传两个坐标，标签相同。〔推断〕两个文字方法采用 `&PosDef` 表达这个边界，机器码中的地址不足以区分源语言的引用和按值传参。

〔观测〕[另四件](../tools/offset_position.py)从两个调用方的条件检查处进入，每条路径各 8 例，含两队、改变一个坐标和仅改半径。记录复制的全部字节，另跑 16 次缺队伍或位置的跳过路径。以空串通过前段，给解析返回值置入单个 X 词元，执行原求值器至减法后，未核对后续格式化。〔逐位〕64 次求值的减法结果均匹配，位置只读 x、y 各 8 字节。八条路径分别清掉目的缓冲的半径均被拒绝。

〔观测〕Windows 还保留数值方法 `0x180120410`，8 例均在 `0x180120418` 和 `0x180120446` 读 x、y。只查 `.text` 中 E8/E9 直接边候选，校正、偏移文字、数值三项分别为 1、2、0。〔未知〕数值方法的原始参数总宽度及是否还有间接调用，保留当前两坐标接口。

## 481. 关卡起点与偏移后缀的对照限制

〔逐位〕[关卡首轮](../tools/campaign_function_rules.py)复用本地 Linux 原件，另建一台独立调用数学入口的模拟器，对照优化普通玩家库。21 关各 8 发，共 168 发，校正文本、有效词元和 541,935 点的坐标相同。另有 21 组迟到提交检查。普通模式按当前回合的士兵查出已接受的开局位置，比较这一批 24 字节位置的多重集，未用它约束调用次序。`level_0` 的 `x/` 和 `level_11` 的 `x` 中，玩家起点半径均为 0.5，采样步长均为 0.01。`level_16` 的 `0` 没有调用文字校正。

〔观测〕只存 x、y 的独立夹具在第三个槽明确补 0。原件复算采样 90 行、校正文本 50 行、攻略第五章边界 64 行，原夹具均未改写。`crossarch_funcs.py --check` 在共用数学库的 F9 对照是 16/16。F1、F2、F5 仍分别有 1、1、5 条既有差异，复算台账通过只要求这些已知差异也可重现。

〔观测〕[六条后缀样本](../tools/nan_c_probe.py)只对比脚本存下的后缀和坐标。前四条以报文 x 代入均不匹配，向零移动一个浮点间隔均匹配。但其中 `1783267628#24`、`1783268357#0` 反向移动一个间隔也匹配。另两条大偏移对照只在原 x 匹配。原探针只打印预设判断，现逐条校验三个输入的实测匹配关系。〔未知〕仅凭格式化结果无法还原这些回放在调用点的确切坐标。

复跑 §479–481 时 `L` 是 Linux 普通、录像或 1.96 v0 普通库，`OLD` 为 `d73e8012` 的对应构建。关卡全量对照用普通库。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/fire_correction_order.py --check --trace --player "$L" --previous "$OLD"
"$P" -B re/tools/offset_position.py --check --trace --negative
"$P" -B re/tools/campaign_function_rules.py --check --player "$L"
for probe in sampler_oracle phase5_guide05_boundary_oracle crossarch_funcs; do
    "$P" -B "re/tools/$probe.py" --check
done
"$P" -B re/tools/nan_c_probe.py
```

## 482. 障碍停止标记与按射手截短路径

〔观测〕Linux 2.0.60 的 `calculate_shot_results` 在 `0x3c3544..0x3c3693` 取最大路径长度，`0x3c36c0` 按路径数分配清零字节，`0x3c36e9` 取障碍锁。按点序号交错查各条路径。路径用尽或撞墙都在 `0x3c37a5` 置位。挖洞即刻影响后续探测。`0x3c3ad8` 解锁，`0x3c3af5` 释放标记，`0x3c3b3b` 合并临时障碍事件，`0x3c3b64` 释放临时表。`0x3c3be1..0x3c3c43` 对每条障碍记录，按射手编号截短所有匹配路径，保留撞击点。此处 `u32` 的加一会回绕。

〔观测〕两个 55 点水平函数自 (−2, 0) 和 (2, 0) 发射。普通双兵各在首点撞墙。再做一组合成输入，开启挖洞，将玩家 7、8 的当前士兵都设为 101。第一个首点挖洞后，后一个首点已经通畅，故标记字节为 `01 00`。仅产生一条 `Obstacle(101, 0)`，后处理仍将两个长度都改为 1。

| 原件 | 持锁写标记 | 释放后写两个长度 |
|---|---|---|
| Linux | `0x3c37a5` | `0x3c3c2c`、`0x3c3c43` |
| Android arm64 | `0x3b6008` | `0x3b62ec` 两次 |
| macOS x86_64 | `0xdf964` | `0xdfdfc`、`0xdfe13` |
| macOS arm64 | `0x9e410` | `0x9e6fc` 两次 |

〔逐位〕按探针固定的表布局，四原件与新 Linux 普通、录像、1.96 v0 三库的首点坐标、障碍坐标、六条脱靶距离、射手、目标、方向、索引和长度一致。旧 `7723dcb2` 三库直接在锁内截短当前路径，同号输入的长度为 1 和 55，额外报目标 103 在序号 6、目标 102 在序号 8 被击中。新 Rust 用例逐组三个目标核对距离，允许不同散列表迭代顺序。空回合四原件读求解器偏移 `32,58,8,56,59`，新三库为 `32,58,56,8,59`，两个锁前只读字段次序仍不同。旧库还会预读偏移 57 的函数模式。

〔观测〕Linux 原件与新三库各跑六组常规输入和两组人为清零长度。7 与 55 点无障碍时共检查 62 个格子，短路径仅在序号 7 置位。两个 55 点路径首点都撞墙时仍读 110 次标记，只查两格。无可用函数时也取放一次锁。这里只观察单线程求解，未测试锁争用。

## 483. 障碍与命中下标的整数转换

〔观测〕对 Linux 原件单独执行十段分支，使用稀疏客体地址或直接设置下标寄存器。`0x3c3786` 起的障碍循环迭代分别检查已用尽、格子空白、碰墙。命中则从 `0x3c41c9` 和 `0x3c42c5` 两个半径比较点进入。`0xffffffff` 碰墙和命中都保留该编号。`0x100000000` 已用尽或空白时不转换，碰墙和命中分别在 `0x3c3a80`、`0x3c533a` 经 `0x9ba678` 调用 `0x925430`，错误为 `TryFromIntError`，对应原版 `graphwar_shot_calculator.rs:189:161`、`307:134`。

〔观测〕新 Linux 三库的求解器各有两个独立的整数转换失败位置，按错误类型虚表、调用目标、错误串及源文件核对。普通库为 `0x4326e4` 和 `0x4329da`，录像库为 `0x44b784` 和 `0x44b9d0`，1.96 v0 库为 `0x43b2fd` 和 `0x43b336`。同一工具链的中间构建只改了停止标记和末点顺序，仍用 `as u32`，三库此检查均失败。

〔推断〕两处用 `u32::try_from(i).unwrap()` 表达，作者使用的具体语法未知。正常采样预算受 `i32::MAX` 限制。十段只验证原版边界，未生成超长对局或将它们计入玩家库整局对拍。

## 484. 同号射手的可达范围

〔观测〕Linux 原版从 `0x47009b` 按玩家取所属士兵，`0x470157` 重填回合名单，`0x470266` 推进回合。最后提交 `0x47552c`、移除等待者 `0x476dd2`、超时 `0x4709ec` 都能进入发射，`0x471825` 调用求解器。模拟四个房间，保留关卡生成及事件分派。五次开局、十次重填、六次求解，`0x3c2c33` 读到的 11 个射手在各自批内均唯一。同房重开时曾看到玩家 91 的旧名单仍指向已移除的 93。当帧开局被拒，下一次成功开局已改为 105。

〔观测〕401 份冻结回放内，按 `EndOfTurnInfo` 收束 1,494 条 `TurnInfo` 并核对等待阶段，共 1,234 组，145 组有多位有效射手。23 条士兵号为零，1,321 条此前已有归属记录，150 条此前尚未看到。没有组内重复的非零士兵号。1,088 次进入执行前的 1,290 条有效 `FunctionActive` 均在当组名单内且不重号，其中 21 组只激活部分射手。〔未知〕其他输入或事件交错能否自然产生 §482 的同号状态。回放记录不能直接代表服务器内存。

## 485. 执行结果时复制末点的时机

〔观测〕在 Linux 原件的 `0x472470` 直接投放一条 `Path`。`0x47282d` 取本条时钟对象，`0x472865` 取末点，`0x472874` 读 tick，`0x472884` 取函数管理器，`0x4728c9` 调用激活方法。新三库均在读 tick 前复制坐标，旧三库在激活返回后读取。每库 7 例、46 步。空路径激活但无末点爆炸。未登记的射手仍调用激活方法，没有标签 36，非空路径仍有标签 44。

〔逐位〕tick 120，已有函数，0、1、29、30 点的正常样本，激活和爆炸的有效字段、期限及状态一致。另在读取时钟或进入激活方法时把末点从 (1.25, −2.75) 改成 (5.5, 8.75)。30、31、60 点三例的爆炸时刻依次为 181、181、182，原件与新库均使用改写前坐标，旧库均使用改写后坐标。人为改写仅用于辨别读取顺序，未观察到正常游戏在此时修改点列。

复跑 §482–485。`L` 为未剥离的 Linux 优化库，`OLD` 为 `7723dcb2` 的对应库，`R` 为冻结回放目录。三种构建分别执行。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/shot_obstacle_order.py --player "$L" --previous "$OLD"
"$P" -B re/tools/shot_stop_flags.py --player "$L"
"$P" -B re/tools/shot_state_oracle.py --check --player "$L"
"$P" -B re/tools/shot_owner_route.py --check
"$P" -B re/tools/shot_owner_replays.py --snapshot "$R"
"$P" -B re/tools/result_path_tail.py --check --trace --player "$L" --previous "$OLD"
cargo test --offline --test waved_phase5_truth one_crater
```

## 486. 实体的三层贴图与关闭名字时的标签

〔观测〕Linux、Android、两份 Windows 及四版 macOS 的双架构共 12 个映像中，`entity_drawer.rs` 各有 36 个 Location 槽、35 个行号，403..512 均为空白。各自 `process` 都有两组皮肤、脸、帽子、标签的获取点。Linux `0x4b4b60` 中的三个贴图入口依次为 `0x4bb6b0 / 0x4bb0a0 / 0x4b9e70`，借用失败位置分属 323:49、346:49、369:49。标签入口为 `0x4ba4a0`。三次贴图更新与获取交错。调用点计数不代表每帧执行次数。空白行内是否有已完全内联的其他函数仍未知。

〔观测〕`6818bffa` 共用一处 `entity_sprite`，本次按三层分开。Linux 普通、录像、1.96 v0 和 1.96 legacy 四种构建均保留独立入口。实体子节点的诊断枚举与索引移入研究区。

〔观测〕关闭名字后，原件存活且有变动的分支从 `0x4b516c` 到 `0x4b51b1` 直接隐藏。死亡分支 `0x4b52df` 取标签，`0x4b5306` 查死亡时间。缺时间或已满 60 tick，在 `0x4b5394 / 0x4b53b3` 查可见性，仅在需要时走 `0x4b53da` 隐藏。用模拟的 Godot 节点对原件与三种 v0 库分别逐事件、按批次派发，每种 7 帧、65 次调用。创建与移动仅隐藏，无变动时不写，死亡帧仍显示淡出的标签。第 60 tick 查后隐藏，下一帧只查，移除后节点清空。三个旧库在创建和移动时各多查一次。此处只核对调用和句柄寿命，未比渲染像素。

## 487. 当前函数与历史行的名字和颜色借用

〔观测〕`GraphwarPlayScreenControl::process` 在 Linux `0x3dcbb0`、Android `0x3e1ea0`、Windows `0x1801954e0`、macOS Intel `0x995b0` 及 arm64 `0xc1350` 均带 353:65、354:55、363:47、364:53、365:43、527:38 六个位置。Linux 原件分别制造当前与历史行的名字、颜色四处借用冲突，另测第三次读取时钟时的冲突，记录进入失败处理前的行写入和借用归还。

〔观测〕三个旧库中两组名字、颜色共用 572:51 和 574:34，时钟在 606:32。本次去掉共用的取值闭包，仍调用 `append_function_entry`。三种 v0 库分别在 575:63、577:46、594:51、596:34 和 616:32 停住。历史行冲突前已清除旧历史、追加当前行并归还相关借用。复跑 18 帧和调试文本，共 89 条记录（当前 24、历史 65）、358 次写入、244 次释放，原件与新库一致。另拒绝 12 个改动行内容、次序、借用或寿命的反例。〔未知〕独立失败位置无法排除原源码使用其他中间方法。

复跑 §486–487。`L` 依次取三种未剥离的 Linux v0 库，`OLD` 取 `6818bffa` 同配置库。`entity_source_gap.py` 另测一对 legacy 库。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/entity_source_gap.py --check --trace --previous "$OLD" --player "$L"
"$P" -B re/tools/entity_hidden_label.py --check --previous "$OLD" --player "$L"
"$P" -B re/tools/entity_label_lifetime.py --check --player "$L"
"$P" -B re/tools/entity_sprite_lifetime.py --check --player "$L"
"$P" -B re/tools/panel_platform.py
"$P" -B re/tools/panel_borrow_sites.py --check --previous "$OLD" --player "$L"
"$P" -B re/tools/panel_rows.py --check --mac --negative --player "$L"
```

## 488. 回放派发栈与网格插入内联的探针复核

〔观测〕本次普通库的回放内联现场从旧探针预期的栈偏移 `+0x80`、寄存器 `r13` 变成 `+0x50`、`r15`。按保存槽、相邻八字节和处理器实参重新识别，派发入口对照出队事件的 72 字节及强引用归还。两种栈布局均能识别，另拒绝 12 个合成反例。Linux、Android 原件和三种 Linux v0 库各测 7 条正常路径、2 个失败入口。调用者边界前未见读取返回值，Rust 返回类型仍属推断。

〔观测〕普通库的网格占用表、已访问集合、结果表都将插入操作内联。按哈希参数、剩余容量判零和扩容目标类型识别 1、4、1 个写入点，另有 4 个只读查询点。五个坐标键写入点均从实际装参指令开始执行，比较四种种子、九对坐标，另测八个交换坐标的反例。旧普通库和新三种 v0 库每库复跑 7 个局面、22 个原点、167 次查询和 1254 个作用域事件。与 Linux 原件核对的路径、查询和借用释放顺序相同。部分内联或未识别的指令形态仍会报错。

```bash
"$P" -B re/tools/tick_return.py --check --player "$L"
"$P" -B re/tools/path_grid_oracle.py --check --player "$L"
```

## 489. 实体编号在四个获取入口的宽度

〔观测〕§486 的 12 个映像共 48 个获取入口，都把第三个参数的低 32 位写入栈。Linux 皮肤调用点 `0x4b5061` 写 `edx`，`0x4b5069` 调 `0x4bb6b0`，`0x4bb6c7` 读 `edx`，`0x4bb6cf` 写入四字节。Windows 调用点传 `r8d`，Android 传 `w2`。macOS arm64 的调用点可传 `x2`，仍能在入口看到 `str w2`。不能仅靠整寄存器传送判断键类型。

〔观测〕`349cc4e8` 在布局前把已有的 `u32` 扩为 `i64`，四个获取方法各自尝试缩回。普通、录像、1.96 v0、1.96 legacy 四库中两组各四个调用点都写 `rdx`。原样传入编号后，32 处均改为 `edx`。〔推断〕沿用位置表及贴图表的 `u32` 键。脚本仍接收 `i64`，仅在研究区检查范围及转换。

〔观测〕用 Linux 原件及三组新旧 v0 库执行实体 107 的创建、死亡和淡出末帧。每库分别保留寄存器原值和将九次调用的 `rdx` 高半部改为 `0xd347beae`，节点、事件和调用记录都相同。旧优化库在本样本同样只使用低位。legacy 库的符号拼写与模拟器不兼容，仅查指令。没有观察到正常游戏的显示差异。

## 490. 待机环的三次箭头调用

〔观测〕Linux `EntityDrawer::draw` 在 `0x4b2e9d` 计算 `A = fractional_tick / 120`，`0x4b2eb1 / 0x4b2edc` 分别直接加上 `2π/3` 和 `4π/3`。第三条弧另用 `0x4b2ebe` 的两次累加。`0x4b30b7 / 0x4b30e8 / 0x4b3119` 依次调用 `0x4b9a70`，`XMM0..3` 为中心 x、中心 y、放大 1.5 倍的半径与当前角度，`rsi` 指向颜色。中心在源码中是一个结构还是两个实参仍未知。

〔逐位〕从角度数组循环改为按顺序调用三次，普通、录像和 1.96 v0 均自然保留独立入口。每库在同时、顺序回合各执行 26 个场景的运行和冻结时钟，共 104 次绘制。依位置分组，组内保序，分别得到 72 组、30 组。306 枚箭头的四个 f64 实参、RGBA 四通道与送绘顶点位型和 Linux 原件相同。三份旧库缺独立入口，`--inline` 只比较送绘结果及三角函数输入。以宿主数学库和模拟节点执行，未覆盖显卡光栅化。

复跑 §489–490。`L` 是未剥离的 Linux v0 玩家库，`OLD` 是 `349cc4e8` 的同配置库。旧、新 legacy 两库只传给 `--static-pair`。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/entity_id_width.py --check --previous "$OLD" --player "$L" --static-pair "$OLD_LEGACY" "$LEGACY"
"$P" -B re/tools/ring_triangle_boundary.py --check --inline "$OLD" --player "$L"
"$P" -B re/tools/ring_draw_lifetime.py --check --player "$L"
```

## 491. Android 根节点查询结果的复制与归还

〔观测〕原件 `0x4b94d8` 查询后，`0x4b94e8 / 0x4b94ec` 分别取返回值中偏移 8 的十六字节和偏移 24 的八字节。`0x4b94f0` 准备归还对象，写入两段后 `0x4b94fc` 归还，`0x4b9504` 使用拷贝绑定节点。新 Android 库先取后八字节，再准备归还参数，然后读前十六字节。以前在固定偏移检查参数的探针误报。

〔观测〕现在逐条核对返回槽、两段载入、释放对象、写入位置及绑定接收者。原件及 25 份保留当前两段借用路径的 Android 构建通过，含旧库和本次新库。在解码副本移除或篡改指令，原件 31 例，每个构建 9 例，共 256 例均被拒绝。历史 `live_backend` 路径仍按独立规则检查。这是 ARM64 静态检查，未在手机上执行。

```bash
"$P" -BO re/tools/android_entity_view.py --check --negative --player "$ARM" --previous "$OLD_BACKEND"
```

## 492. 曲线内联后的前缀、颜色和淡出槽

〔观测〕本次 Linux 普通库中曲线更新内联进 `GraphwarPlane::draw`。原先路径、射手编号、显示长度位于 `rsp + (0, 0x18, 0x148)`，本次改为 `(0x160, 0x10, 0xe0)`。1.96 v0 是 `(0x158, 0, 0x138)`，`r15` 先存总长度，取小值后复用为颜色。录像版仍可直接截获调用。检查器按三种已确认的完整组合校验路径和长度读取、同一射手编号、显示点数截断、颜色合流、查表实参与淡出来源。局部混搭不能通过。

〔逐位〕用 `"$P" -B re/tools/function_draw_reveal.py --check --player "$L"` 分别跑三库。运行和冻结时钟各 497 帧，4207 次追加、2088 次头部位置记录、7 次排队释放。与 Linux 原件逐帧比较登记字段，含点坐标和颜色。另在三种内联布局上各改动 11 次解码结果，错槽、长度、编号、无符号比较、颜色位移、淡出时刻、调用目标和跳转顺序等 33 个反例全部拒绝。此处未测像素。

## 493. 服务端连接处理器的两次独占借用

〔观测〕Linux、Windows、Android 2.0.60 和四版双架构 macOS 共 11 个映像。每份 `graphwar_server_connection_handler.rs` 的 24 个 `panic::Location` 覆盖 23 行，70:28 至 206:42 之间没有此类记录，但均能找到第 196 行的接入错误日志。Linux `0x45b07c` 将 `WouldBlock`（本库编号 13）与其余错误分开。后者在 `0x45b23d` 取 UTC 时间，`0x45b276` 先将错误格式化成临时字符串，`0x45b2c6` 再打印完整行。复原端拆开原先合并的模板。单查日志文本会遗漏这一步。未在实际监听器上触发该错误。

〔观测〕从 Linux `game_server_thread` 内联构造的 `0x4507b5` 接入受控 Rc，在 `0x8f44f0` 和 `0x3d38f0` 截取设置非阻塞及订阅实参后返回。原件 在 `0x4507cb`、`0x4507f2`、`0x450802` 和 `0x450f3a`向同一借用计数依次写 −1、0、−1、0。旧库两段均写 +1。复原端改用两次 `borrow_mut()`。〔推断〕订阅方法写为 `&mut self` 与此一致，内联现场无法证明原始签名。

〔逐位〕原件与新旧各四库（普通、录像、1.96 v0、1.96 传统符号）各跑六例。正常时 43 个事件名的字节及次序相同，7 张虚表和 6 个调用主体的共享关系相同。〔观测〕第一段开始前或两段之间分别模拟额外共享或独占借用。原件在 68:28 或 70:28 截停。对共享冲突，旧库仍订阅 43 次，新库在相应位置停下。另模拟设置非阻塞失败，原件到 68:76，九份库都未订阅。止于报错入口，未测展开或真实冲突的可达性。

`L` 和 `OLD` 分别取本次与 `12937afa` 同配置的 Linux 库。下列首条查三种 v0 构建，第二条另涵盖传统符号。

```bash
"$P" -BO re/tools/server_accept_sites.py --check --player "$L" --previous "$OLD"
"$P" -BO re/tools/server_constructor_loans.py --check --player "$L" --previous "$OLD"
```

## 494. 电脑管理器的无行号区间和两个线程入口

〔观测〕`"$P" -BO re/tools/bot_profile_sites.py --check` 覆盖 §493 的 11 份映像和旧 Windows。电脑管理器在 84:33 与 195:26 之间均无位置记录。12 份映像中 195、197、199、201、203 行第 26 列的五条引用均成组出现。八份在 `add_computer_player`，macOS 2.0.57 和 2.0.60 的两种架构则在 `handle_server_remote_event`。〔推断〕后四份符合远程分发内联建档的形态。〔未知〕85 至 194 行中被消除或完全内联的代码。

〔观测〕Linux `0x955950` 的析构槽为 `0x43c300`，调用经 `0x43b3b0`、`0x438780` 到 `0x47a300` 的电脑线程。另一个候选 `0x57c030` 是 `0x968c78` 的析构槽，调用经 `0x57af20` 到 `0x57a150`。后者引用五个 `reqwest-0.12.5/src/blocking/client.rs` 位置。〔推断〕此候选对应阻塞 HTTP 客户端线程的清理。不能凭相似指纹将其算作缺失的电脑管理器方法。

## 495. 注册电脑玩家时的五个请求

〔观测〕Linux `0x478fc0` 建档。在 `0x47913c` 分配 7 字节名字时尚未借用队列。`0x4791c6/0x479212/0x47928a/0x479305/0x47937f` 分别取得独占借用，各次调用 `0x3d3530` 后立即归还。皮肤、面部和帽子的字符串分配各在相应借用内。旧库整段仅借用一次，另有 120 字节的事件向量。现在直接写五个请求，将原先的测试用事件列表和指定随机字的入口移到研究区。

〔逐位〕在真实客户端构造后调用管理器，固定取名随机字，玩家 7、等级 55、精英数 40、每槽 5、上限 15。Linux 原件和新旧各三种 v0 库的队列依次为 `59/Wolfram`、`50/bot_3`、`52/no_face`、`54/no_hat`、`66/None`。比较有效字段，排除填充和未用字节。

〔观测〕另五例在开始前或前四次调用已取得接收者时，使管理器后续取到一份已有共享借用的队列。原件及新库停下前分别写入 0、1、2、3、4 条，旧库写入 0、5、5、5、5 条。原件依次在 §494 的五处截停。用 `"$P" -BO re/tools/bot_profile_borrows.py --check --player "$L" --previous "$OLD"` 复核。此处只构造借用冲突，未证明正常联机能替换队列或触发错误。

〔逐位〕另用 `"$P" -B re/tools/dual_end_bot_profile_truth.py --client "$CLIENT" --no-build --suites all --headless` 检查实际加载的普通库。原版作房主的一局双方轨迹各 5156 点，复原版作房主的一局各 4333 点。逐局比较主客两端的点列摘要相同，转发时无注入和修改。资料页和静音操作后的配置文件逐字节相同。这两局的函数不同，不能据此比较两端的选函数策略。

## 496. 关卡生成的重试与最后两次队列借用

〔观测〕Linux `generate_level_custom` 从 `0x466d20` 进入。`0x4671ce` 检查队列借用，`0x4671e1` 经 `0x9baee0` 调 `send_buffer`，`0x4671e7` 归还借用，`0x4671eb` 根据归还结果再次检查。成功才在 `0x4671f1` 关闭暂存，`0x4671f6` 清零借用。两条错误路径分别引用原文件 86:26 和 87:26。复原端将发送和关闭暂存分成两条语句。

〔观测〕原件、新旧普通版、录像版与 1.96 v0 共七库。替换管理器查询、单个实体放置和两个闭包，执行真实的空缓冲发送。第 1、4 轮士兵失败，第 2、5 轮靶子失败，第 3 轮验收拒绝，第 6 轮成功。每库均两次生成地形，按当前名单借用，验收时已归还名单和本轮 Rc。发送前注入共享借用都会截停。另在调用返回、释放借用前模拟多一份读者，原件及新库在第二处截停，暂存保持开启。旧库仍关闭暂存。〔未知〕普通对局中是否可能出现这个冲突。

〔观测〕另跑真实地形包装器 `0x466c20` 和验收闭包 `0x4661a0`。前者在调用地形生成时克隆一份 Weak，参数为 5。后者用 `level_balance.jsonl` 的 20 组输入，提供固定的路径、管理器和队伍响应，七库的判定、Weak 克隆、按次借还队伍和名单释放顺序一致。

## 497. 放置时的位置借用和三个障碍采样点

〔观测〕Linux `place_entity` 的 `0x465c22` 借用位置表取得名单，`0x465c95` 再借一次，`0x465ca4` 查坐标。找到时，`0x465cda` 经 `0x9baca8` 调 `Vector2D<f64>::length`（`0x887090`），`0x465cf9` 比较距离与半径加 0.5 再加 2 的结果。两处借用计数均为 2。旧库提前归还内层借用，计数为 1，并直接计算平方和开方。新库用 `if let` 保持借用到比较结束，并调用向量长度方法。

〔观测〕`0x465e5d`、`0x465e65` 和 `0x465e78` 按半径 1/2、1/4、1 形成三点，查询顺序为 1/4、1/2、1，命中即停。在同方向三次查询前已得到的坐标分量数，原件及新库为 6、6、6，旧库为 2、4、6。计入短路情况，共计算 8616 和 8120 个分量。保留提前算点和按距离短路两项条件。

〔逐位〕§496 的七库另加新旧 1.96 传统符号构建，共九库。每份 61 例，包括缺队伍、缺位置、距离阈值及相邻浮点值、第 100 次尝试与全部 48 个首次受阻位置。以固定随机字、模拟管理器和宿主 `sincos` 跑每份库的 408 次尝试、212 次距离比较和 4060 次障碍查询。逐项比较 10635 条事件记录和比较实参，含坐标与最终写入的三个浮点字段。旧库这些有效值也一致。此处没有比较整局随机分布。

## 498. 回合结束时读取靶子编号

〔观测〕Linux `queue_end_turn_trigger` 的闭包 `0x4759f0` 分两遍查靶子。先在 `0x475b78` 共享借用生命表，`0x475b80` 读编号。找到仍存活的靶子后归还第一遍的目标表借用，再重新遍历，每次在 `0x475d17` 独占借用生命表，`0x475d23` 读编号。旧库两遍都在借用前读编号。仅把解引用移到传参处，保留 `Iterator::any` 的中间构建只对齐了第二遍。两遍都改为显式遍历后，三份新库都匹配。〔推断〕这些源码写法影响了本次优化结果，尚不能确定原始语法。

〔逐位〕§496 七库在空表、全灭、单靶和第二靶存活四例中的查询、重置编号一致。第五例固定名单 `[2, 0, 4294967295]`，在每次写借用计数时临时反转当前编号的 32 位，进入查询或写入函数时恢复。原件及新库查询收到 `[4294967293, 4294967295]`，重置收到 `[4294967293, 4294967295, 0]`，旧库均读到反转前的编号。测试在查询回合管理器时停止。该改写仅用于区分取数时点。

## 499. 跳过投票的读取范围与相邻两个事件

〔观测〕Linux `handle_chat_message` 的 `0x473d75` 查重、`0x473de5` 检查是否全员已投。Linux、Android、Windows 2.0.60 和四版双架构 macOS 每份各跑 30 例，在 1、10、15、16、17 和 32 票时逐个读取 32 位编号，命中即停。旧库在至少 16 票且首项命中的受控案例中一次查找覆盖 16 项。复原端改用 `iter().any(...)`，三份新库在此处都只读 1 项。将测试用的三态结果移到研究区。〔推断〕编译器也可能改变访问宽度。正常人数上限为 10，尚未观察到实际投票结果受影响。

〔观测〕另核对 §496 七库各 24 条聊天输入、40 条函数点列输入、6 条外观输入。未发现有效字段、分配和借用次序差异。`0x4758b0` 在状态 3、4 清除全部匹配的待发项，名单清空时发 38，初始已空时也发。`0x4741a0` 处理匹配皮肤时，在持有效果表和队列借用期间发 56（Ash），`0x474318` 归还队列，`0x474328` 登记效果。这里只截取调用，未执行下游开局或画面呈现。

§496 至 §499 的复跑方式如下。`L` 和 `OLD` 分别为本次和 `4bdcfd93` 的同配置 Linux 库。传统符号版只跑第二条。

```bash
"$P" -BO re/tools/level_generation_loans.py --check --player "$L" --previous "$OLD"
"$P" -BO re/tools/level_place_loans.py --check --player "$L" --previous "$OLD"
"$P" -BO re/tools/target_reset_order.py --check --player "$L" --previous "$OLD"
"$P" -BO re/tools/state_tail_events.py --check --player "$L" --previous "$OLD"
"$P" -B re/tools/skip_vote_reads.py --check
```

## 500. 轨迹嗡鸣交给引擎时的资源引用

〔观测〕在 §257 的 Linux 2.0.60 路径，`0x4c01b9` 调 `0x3ebb80`，绑定名为 `AudioStreamPlayer.set_stream`，签名号 `0x83c5a37d`。非空分支在 `0x3ebb9e` 经转换、克隆和 `0x41d19d` 调 `RefCounted.init_ref`。分发后 `0x40abc2` 归还传参临时引用。`0x4c01d8` 开始播放，`0x4c023c` 归还局部生成器，`0x4c0285` 插表。

〔逐位〕原件、`4bdcfd93` 和 `82206c94` 的普通版、录像版和 Rust 1.96 v0 版共七库，每库三例，分别截取 14、13、14 次引擎调用。第 101、102 刻的播放器、生成器与播放接口句柄逐项相符，采样率、缓冲秒数和起播位置的 `f32` 位型分别是 `467a0000`、`3dcccccd`、`00000000`。第 108 刻到期，先移出表，再校验实例，有效才请求 `queue_free`。第三例直接销毁整表，请求时表长仍为 1。这里用零可写帧和引擎替身，设置流的包装器内部另核静态调用边。强引用计数从 2 到 1 只对应游戏侧 PCM。

〔观测〕同一 Linux Godot 4.7.2 引擎另有持有者。`0x3571189` 取播放器内部对象，非空成功分支 `0x35711a6` 和 `0x35711e0` 成对增减引用。内部 `0x3570fff` 写 `+0x1a0`，`0x357100b` 为新流增加引用，`0x3571027` 归还旧流，析构路径 `0x2f912dd`、`0x2f912ea` 取出并归还现存流。`0x3b24990`、`0x3b24997` 登记和增持的是播放对象。`queue_free` 在 `0x2ae4212` 一带把编号记入删除队列，`0x2aecf20` 另行处理队列。以上调用边不能用来决定某次混音时的引用计数。

## 501. 音频重采样的退出现场

〔观测〕§466 首次未退出仍判失败。重核当时的五份快照，四份位于同一播放对象和栈的回填路径，另一份栈不同，拒绝。四份的步长均为 `0x8000000000000000`，每轮扣 `0x800000`，余数均为 `0x1c2000`。第一份还剩 1,087,162,539,243 轮，末份还剩 1,085,314,543,573 轮。〔推断〕只有假设之前步长一直为 23,777 且从零起步，才能得到之前的帧数模 8,388,608 为 8,192。错栈、乱序、重复取样均作负对照拒绝。

〔逐位〕固定 Linux Godot 4.7.2（SHA-256 前缀 `8d106cbe6144`），只执行 `[0x3af3ec5, 0x3af3f15)` 的换算，不执行回填。15 组合成输入下核对寄存器与栈上的步长。音高和全局速度为 1、输出 44.1 kHz 时，16 kHz 得 23,777，44.1 kHz 得 65,536，零输入速率得 0。多种非数输入和越界输入能得到首次现场的高位步长，无法据此唯一还原输入。

〔观测〕`0x3b7a6ea` 将生成器地址写入播放对象 `+0x608`，`0x3b93cf0` 经此取速率。`0x3b23930` 区分模式 0、1 和其余值，第三路取 `+0x24c`。生成器的首字可在析构期间 `0x3ba4390` 就改成 `0x58f1d78`。读到与生成器虚表 `0x818eb60` 不同的值只说明取样点标识不同，不能据此证明存储已回收。标识相同也不能单独证明对象身份。

## 502. 只在测试副本保留音源

〔观测〕同一引擎启动原版和 `82206c94`，在私有网络中跑平线、斜线两份合成回放。调试器仅跟踪自己启动的进程，按线程、播放对象和栈配对速率读取、换算入口、步长落栈。额外对照仅在测试脚本中于播放器退出场景树时保留生成器引用。八轮界面与音效记录一致。下表给出生成器标识不同的次数与完整配对次数。

| 合成回放 | 原版 | 复原端 | 原版保留 | 复原端保留 |
|---|---:|---:|---:|---:|
| 平线 | 0/9 | 1/17 | 0/17 | 0/17 |
| 斜线 | 1/41 | 1/49 | 0/49 | 0/49 |

〔观测〕上述三次标识变化时步长仍为 23,777。另跑 `82206c94` 开发版自测，两轮各 34 组、783 项均执行且正常退出。原样运行 1,216 次配对中 18 次标识不同，其中 12 次步长 23,777，5 次为零，1 次为 65,536。保留 19 个生成器的对照中 1,253 次均为正常标识和步长。`4bdcfd93` 另一次原样运行 1,496 次中 18 次标识不同，7 次零步长，保留 20 个时 1,438 次均正常。另有一次早期调试器返回 255，未留原因，仍计失败。工具现单列非零退出及有限的诊断信息。

〔观测〕早期监测器只接收标识变化时的零步长。把标识、步长及返回速率是否恰为正负零分开计数后，`82206c94` 两轮又各执行 783 项并退出。原样运行的 1,224 次配对中 18 次标识改变，其中 8 次步长为零，只有 1 次返回速率的绝对值位型为零。其余 1,206 次标识正常的配对均为 23,777。保留 19 个生成器时 1,246 次均正常。

〔未知〕未再次观测到 §501 的高位步长。零步长与该步长的结果不同。调试器会改变调度，采样次数也有波动。保留资源的对照无法证明首次未退出由哪次读取引起，不能外推原版发生率。C-34 继续开放，玩家代码没有延长音源寿命。

复跑时 `L` 为 Linux 玩家库，`PLAYER` 和 `DEV` 为含对应库的目录，`SERVER` 为开发版配套的 `serve_match`。最后两条在回环已启用的隔离网络运行，最后一条另需本地冻结回放。旧现场的四份快照仅用于 `--snapshots` 复核，未随仓库提供。

```bash
"$P" -B re/tools/function_audio_resource.py --check --player "$L"
"$P" -BO re/tools/godot_audio_step.py --check --godot "$GODOT"
"$P" -B re/tools/audio_mix_scene.py --check --client "$PLAYER"
"$P" -B re/tools/audio_mix_scene.py --check --client "$DEV" --selftest "$SERVER"
```

## 503. 曲线揭示时的起始刻和颜色

〔观测〕Linux `GraphwarPlane::draw` 在 `0x4b67a0` 读 32 位起始刻，`0x4b67a8` 将零扩展值转成双精度。`0x4b69a7..0x4b69d1` 组装 RGB，`0x4b69ec` 用 `r9d` 传入 `0x498c70`。Android 在 `0x4bccd0`、`0x4bccdc` 读刻并无符号转换，`0x4bce64`、`0x4bce80` 装好颜色并调用。两个 Windows 版本和四版双架构 macOS 也核对了这两个字段。`revealed_points` 和 `color_from_packed` 直接接收 `u32`，删去扩至有符号 64 位的中转。〔推断〕两段辅助实现的具体源码边界仍未由独立入口证实。

〔逐位〕原版 Linux 分别与新旧普通、录像、Rust 1.96 v0 库比较。在运行和冻结时钟下各跑 20 帧。四个起始刻为 `101`、`0x7ffffffd`、`0x80000064`、`0xffffffb0`。依次取起点、下一刻、再过 9 ms、第 4 刻和第 67 刻，检查从未出现到 30、46、120 点直至释放。每次 480 次添点、60 次头部绘制和 4 次释放，四种配色的 RGBA 浮点位型和记录摘要一致。另静查 1.96 传统符号版。旧库已优化掉中转，未见视觉变化。

〔观测〕`client_flow_ledger.tsv` 的 P12、P13 保留历史名称。现行玩家路径在 `GraphwarFunctionManager` 按整数刻选出可见轨迹，平面按小数刻决定揭示点数。接收诊断用有符号输入的 `is_active_function`、测试时钟 `ticks_for_frame` 和独立镜像查询移入 `re/scaffold/graphwar_plane_diagnostics.rs`。正式绘制和诊断用同一 `team_mirror` 判断。

## 504. 历史行和第三次取时钟之间

〔观测〕Linux `process`（`0x3dcbb0`）在 `0x3dd7b3` 和 `0x3ddaef` 两次调用 `append_function_entry`（`0x3d9590`）。Android 对应 `0x3e27dc` 和 `0x3e2a70`，目标 `0x3df07c`。Linux、Android 及四版双架构 macOS 共十份映像中，该文件第 275 到 544 行的 18 个位置均能在 `process` 中找到，第 366 到 526 行没有直接定位。〔未知〕这 161 行的原始语句、方法边界和内联情况。不能按空白长度推算遗漏方法数。

〔观测〕原版 Linux 与 §503 新旧各三库，每库 9 帧、233 次观察，8 个交换顺序的负对照均被拒绝。在既显示又刷新历史的路径，先持有时钟、游戏状态、函数、历史、回合、士兵、模式、名字和颜色模块的强引用。每条历史行先归还颜色借用，追加，再归还名字借用。归还历史借用后逆序释放九个强引用。未走这段刷新的路径只取前两个模块。检查止于第三次取时钟之前。

## 505. 播放与暂停按钮分别在何处借用加载器

〔观测〕§487 后续的第三次时钟读取在 `0x3ddcaa`，`0x3ddcdb` 检查冻结值。暂停时在 `0x3ddea8` 借用加载器并取播放图标，运行时在 `0x3ddd03` 借用并取暂停图标。两路都在读取现图标前归还借用，图标不同时才设置。`0x3de29c` 释放时钟强引用。`0x3de329`、`0x3de34c` 分别查询微分和普通模式下的 Y 键，需改变时 `0x3de373` 写入。Linux、Android、Windows 和两种 macOS 架构的 2.0.60 版均在该方法中引用第 527、530、535、544 行。

〔观测〕原版 Linux 和 §503 新旧各三库分别测试五种冻结值、三种现图标、两种模式、两种禁用状态共 60 例。新库分别进入两条图标读取和写入路径、两条 Y 键读取路径。旧库三项各只有一处调用。三种人为独占冲突中，原版暂停、运行、模式读取依次定位到 `530:54`、`535:54`、`544:42`。旧库两条图标路径共用一个位置，冲突时还未读冻结值。分开两处加载器借用后，新库均先读取冻结值，三处冲突可单独定位。`None` 的编码按各版指令识别。图标枚举、手动帧驱动和诊断用禁用位转换只留在研究区。

以下 `P` 指本地虚拟环境解释器，`L` 和 `OLD` 分别为当前与 `82206c94` 的同配置 Linux 库。1.96 传统符号版只跑第一条。静态检查需要相应版本的本地原件。

```bash
"$P" -B re/tools/curve_fields.py --check --player "$L"
"$P" -B re/tools/curve_tick_rgb.py --check --player "$L"
"$P" -BO re/tools/panel_history_sources.py --check --history
"$P" -BO re/tools/panel_history_release.py --check --player "$L"
"$P" -B re/tools/panel_platform.py --check
"$P" -B re/tools/panel_icon_loans.py --check --previous "$OLD" --player "$L" --split-icons --split-y
```

## 506. 截图和录像在谁持有路径时生成反馈

〔观测〕在用户提供的 Linux 2.0.60 `INode::process`（`0x3a5760`）内，从选取保存路径到重新启用按钮逐次记录调用、面板借用和写回。PNG 成功时，先清除面板，再独占借用面板，在第二次借用中复制路径（返回到 `0x3a5fe1`）并显示。没有面板时不复制。摘要和片段在调用录像写入器前就复制了路径（`0x3a7740` 和 `0x3a84f3`），即使缺少面板也照常复制。保存失败时，三条路径都在第二次借用内才生成报错文字。录像还先释放写入器。面板缺席时跳过这份文字，保存结果日志仍有自己的格式化。

〔观测〕`media_feedback.py` 在帧驱动中替换了取图、编码、写入和文字面板等边界，保留客户机分支、借用检查、字符串复制、错误文本格式化和时间相加。分别执行原件、改动前 `b6fcdedd` 和本次录像库，各 28 帧。表中“错误”只计面板报错的构造。次数来自 `--trace` 中的 `clone-png`、`clone-mp4` 和两种 `error-` 事件。

| Linux 库 | 记录事件 | PNG 复制 | MP4 复制 | 错误 |
| --- | ---: | ---: | ---: | ---: |
| 2.0.60 | 608 | 3 | 17 | 6 |
| 改动前录像版 | 591 | 0 | 0 | 9 |
| 本次录像版 | 608 | 3 | 17 | 6 |

三种无编码器构建（1.99.1、1.96.0 的 v0 与传统符号）各跑其中 10 帧，旧库每份 138 个事件，本次每份 139 个。对新库逐案比较包含借用、按钮、日志及时间在内的序列。旧库先单独要求重现早构造、借用参数等差异，再对齐其余事件。直接拦截写入器时注入 `Err(Kind(NotFound))` 并检查输出。最初复用了 1.96.0 的 `Other` 编码，在 1.99.1 被解释成另一种错误。两版 `NotFound` 的该处合成值均为 3。若经过外层适配器，按其自身返回布局另走一组参考调用。

〔观测〕独立的 `media_arguments.py` 在原件中执行 32×32 RGBA 编码与封装，拦截文件接口。正常、打开出错、写入出错三种情况下，均由写入侧在 `0x4f0a8d` 释放 9 字节的路径。macOS 2.0.60 两种架构各有三处相应的复制、失败格式化和加时调用。〔推断〕据此将录像入口改成接收 `String`，在保存回调中借用。延迟构造面板文字所用的闭包是复原写法，无法凭机器码确认作者采用了相同的 Rust 语法。

## 507. 三次加时与根节点内部行号

〔观测〕Linux 截图、摘要和片段分别从 `Instant::add` 返回到 `0x3a60ad`、`0x3a7de7`、`0x3a8aa8`。面板借用结束后再加三秒，写回秒及纳秒，然后恢复按钮。缺面板时截图仍计时，录像不计时。当前时刻等于到期时刻时未清除。两次保存落在同帧时可见后一次覆盖前一次。测试用不同的时刻区分这两次写入。

`--split-deadlines` 比较每个调用位置对应的用例及帧内序号。改动前录像库只有两处。一次中间构建虽然也给出 608 个事件，录像的成功和失败却分别实例化，共五个调用位置，已实测被拒绝。本次摘要、片段各自只有一个位置。〔未知〕录制中尺寸改变时的提前退出仍是复原端另设的处理，不在本组等价结论内。

〔观测〕`root_media_sites.py` 从两侧定位到根节点 `904` 与 `1246` 行之间的区域。Linux、Windows 和 Android 2.0.60 各有 36 个源位置，macOS 2.0.60 双架构还各有 `965:59`、`1047:67`、`1121:59` 与上述三种加时对应。Linux 的 36 个位置覆盖 30 行，引用都来自排序更靠前的 `process` 组。按全文件定位符切开后最长连续未定位段为 `1130..1245` 共 116 行。若额外考虑 `init` 的三处格式化行号 1215、1223、1234，最长为 85 行。这两种口径分列，格式化行号没有加入定位符统计。Linux 上还分别执行了三条命令行解析失败和三条媒体日志路径。旧版 macOS 可见独立的 `log` 名称，不能由此推定目标版本的独立函数边界。

## 508. 编译器保留部分调用时的复查

〔观测〕录像版根节点在反馈处调用 `clear_state`，到期处内联同一操作。`play_text_scene.py` 分别检查两次独占借用、同一面板槽和标签地址，跟进独立方法中的类型检查和清空调用。开发版仍读取调试布局。本机与原件实景对照，开发版、录像版各通过 8 个面板检查点、91 次标签调用（含 6 条函数记录）和两段录像加一张截图的 38 次标签调用。选关探针另遇到后端建立本地客户端保留独立入口，现分别核对该入口的接收对象和内联时的服务器端口调用，均检查三次借用和选关键的读取次序。

〔观测〕同批普通库在 `handle_turn_info_event` 里调用独立的 `Builder::spawn_unchecked`，任务由 RDX 传入，RSI 指向默认构造器。录像版走内部 `lifecycle` 调用，任务指针在栈上。`BotLaunch` 对两种实参分别校验调用者范围、目标和构造器，拒绝混入两个候选入口。1.96.0 v0 普通库还内联了 `add_event`。探针要求原件实际到达 `0x3d3530`。所有构建都在独占借用中检查 FIFO 长度写入，在归还之前读取已写完的 72 字节事件，核对标签 35、射手 101 和两份单字节函数文本。退出探针截获启动参数并提供合成句柄，真实工作线程的退出时序需要另测。

以下 `P` 指本地虚拟环境解释器。`V`、`OLD` 分别为当前和 `b6fcdedd` 的 Linux 录像库，`L` 是普通库，`C` 是带编码器的客户端目录。无编码器的媒体子集用同配置库替换 `OLD`、`V` 跑第三条。历史扫描需自备各版映像。

```bash
"$P" -B re/tools/root_media_sites.py --check --history
"$P" -B re/tools/media_arguments.py --check
"$P" -B re/tools/media_feedback.py --check --trace --split-deadlines --previous "$OLD" --player "$V"
"$P" -B re/tools/media_frame_paths.py --check --player "$V"
"$P" -B re/tools/play_text_scene.py --check --client "$C"
"$P" -B re/tools/root_command_scope.py --check --player "$L"
"$P" -B re/tools/bot_module_lookups.py --player "$L"
"$P" -B re/tools/bot_exit_receiver.py --check --player "$L"
```

## 509. Linux 原版从机器人求解返回到关闭扩展

〔观测〕§19.1 和 §358 中复原端的卸载保护涉及仍在运行的搜索。本次另取已完成搜索的正常退出样本。在本机使用用户提供的 Linux 2.0.60 主程序、同包动态库及 PCK，逐文件比对 `host_exit.py` 中的三个 SHA-256。每次从新目录启动副本，隔离 HOME、XDG、网络及显示，不连接外部房间。每对先直接启动一次，再由 GDB 18.1 启动一次，同对游戏参数相同。

| 最终脚本的样本 | 直接运行 | 带观测点 | 观测范围 |
| --- | --- | --- | --- |
| 无界面，120 帧后退出 | 2 次返回 0 | 2 次返回 0 | 启动至扩展关闭，无对局 |
| 本地房间，同时制，一个低难度电脑 | 2 次返回 0 | 2 次返回 0 | 正常结束服务器，带观测点的两次另有求解与线程记录 |

〔观测〕房间组在私有 1920×1160 Xvfb 内用 X11、OpenGL Compatibility、软件绘制和 Dummy 音频。向自己启动的窗口发送正常关闭请求。只对带观测点的进程记录下列事件。无调试器的对照检查服务器正常停止日志、游戏横幅和进程状态，不由此认定哪一帧结束了计算。

1. 工作线程执行原库 `0x438810` 到 `0x47a300` 的调用，入口栈顶等于库偏移 `0x438815`，返回点栈指针比入口高 8。两点匹配 GDB 线程号、Linux TID 和 `/proc` 任务的启动刻。这里只能确认求解函数返回。
2. 收到该线程的 `thread_exited` 事件。第一次目标扩展反初始化派发时，该进程的任务目录下已无该 TID。测试没有在求解中途请求退出，也没有测量无断点时各事件的间隔。
3. 宿主 `0x2ff0c78` 间接调用库的 `0x436240`。对同一扩展及用户数据逐次匹配级别 2、1、0 的派发和入口，另核返回地址及栈位置。工作线程两处硬件观测点在首次派发时换成入口和关闭返回点。
4. 同一主线程在宿主 `0x149bea7` 调 `dlclose@plt`，`0x149beac` 读取到返回值 0。核对同一扩展、加载器、栈和上层调用位置。以上宿主地址为非 PIE 主程序虚拟地址，库地址为相对库基址的偏移。

## 510. 关闭返回时的库映射

〔观测〕四次带观测点的退出中，在 `dlclose` 调用前和刚返回时，主线程均存活。暂停同一进程的全部可见线程后读取完整映射，原版库的可执行页都仍覆盖 `[base+0x37b000, base+0x950000)`，首个文件偏移 `0x37a000`。校验连续区间、权限、文件偏移、路径、设备号与 inode，同时检查主程序、栈与 vDSO。系统页大小为 4096 字节。〔未知〕两次快照间是否重映射、映射留存的原因、后续消失时点及仍有搜索在运行时的原版退出行为。本次维持 §19.1 中复原端的等待逻辑，继续作为工程差异登记。

〔观测〕开发探针时，早期窗口关闭工具未能确认事件送达，超时清场的运行未计入。第一次线程对照在 GDB 中捕获 `continue` 的文本时缺少退出事件输出，按失败处理。保留输出后仍须同时满足线程退出记录与任务消失两个条件。另一次文件身份校验在本机 Btrfs 下误拒绝，独立只读映射实测同一文件的 `stat` 设备号为十进制 0、42，映射表为十六进制 `00:24`。现分别对两份映射表核对设备号，并向已打开文件核对 inode。初期试跑均不计入 §509 的次数。

`--pins-only` 只核文件，`test_host_exit.py` 只测合成正反例。运行对照需本机 Linux x86-64、4 KiB 页、可用的用户命名空间和硬件执行断点、带 Python 与线程退出事件的 GDB。窗口组另需 Xvfb、Xlib、xdotool、xprop 和本地软件渲染。以下从仓库根运行，`P` 为本地 Python 绝对路径。窗口组用临时挂载隔离 X11 套接字。保留本机运行日志，不提交素材、绝对地址或进程转储。

```bash
export P="$PWD/.reference/venv/bin/python"
"$P" -B re/tools/host_exit.py --pins-only
"$P" -BO re/tools/test_host_exit.py
unshare --user --map-root-user --net bash -ec '
  ip link set lo up
  exec "$P" -Bu re/tools/host_exit.py --live'
unshare --user --map-root-user --net --mount --fork bash -ec '
  ip link set lo up
  mount --make-rprivate /
  mount -t tmpfs -o size=512m,nosuid,nodev,mode=1777 tmpfs /tmp
  exec "$P" -Bu re/tools/host_exit.py --room'
```

## 511. 相邻位置组之间可能还有其他函数的定位行

〔观测〕按[原判据与第 9.9 节补记](../fixtures/file_structure_plan.txt)复算原版 Linux 2.0.60。取被引用定位槽数最多的 20 个文件并补入数学模块，合计 1,752 个槽。按主文件分组有 1,525 个不同行号，加入同文件其余引用后为 1,549 个。239 个同锚组覆盖 292 个起点。对每一对相邻组，以后组最低行减前组最高行再减一，正值共 168 对、5,429 行。其中 44 对内部仍有定位，共 310 行，有 11 行不在相应文件的主文件组内。

〔观测〕以 `83363cb6` 的源码及其同一份 GDExtension 开发库重算旧表与新表。239 行的文件、地址、起始行、组内起点数、匹配档、复原落点与顺序资格均相同。旧表 79 条 G1 至 G4 记录的文件、区间、形态、数量都保留。按全部引用行切开正跨度，得到 369 段、5,119 行。若计各文件首末定位之间所有连续无锚段，共 994 段、8,963 行。另用按整数行号逐行查有无引用的独立实现复算，以下各计数相同。

| 阈值（行） | 达标相邻跨度 | 有达标子段的跨度 | 跨度内达标段 | 全文件达标段 |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 11 | 6 | 6 | 8 |
| 200 | 2 | 0 | 0 | 0 |
| 288（本次主阈值） | 1 | 0 | 0 | 0 |
| 400 | 0 | 0 | 0 | 0 |

根节点的 `905..1245` 见 §507。状态管理器的 `661..866` 跨度内有 32 个定位行，最长连续无锚段只有 62 行。另有两段不在正跨度中，分别是对局面板 `366..526`（§504）和服务端连接处理器 `71..205`（§493）。[组间与连续段明细](../fixtures/file_structure_gaps.tsv)因此有 79 加 8 行。〔未知〕无定位行中实际有多少函数。有效内联、无须生成错误位置的操作和裁剪等情形仍需单独核对。

## 512. 校准文件顺序时如何拒绝缺失的对照

〔观测〕Linux 原件的 `0x4ed670` 在 `0x4edf1f` 引用槽 `0x95fec0`（`src/math_function.rs:75:10`）。`0x4eb920`、`0x4eb9d0`、`0x4ebbe0` 的指令 `0x4eb9b9`、`0x4ebbce`、`0x4ec0bd` 都引用 `0x95fe90`（`184:24`）。原版两个已知方法最低定位行 75、184。复原端 `MathFunction::new` 与 `MathFunction::evaluate_recursive` 在本次源码为 137、210 行。第 3 版对照核这两个方法，拒绝同名异类、缺名、歧义、逆序和共享槽漏项。三个共享引用无法证明三者之间的源码顺序。

〔观测〕本次开发库 SHA-256 为 `b83f8ff4e737a6aeabb95dbdbace243ff0a3c4a92b0ef04aac2b1d8b4d400a93`。在 464 个可对应的方法中，相邻顺序对照为 391/394，校准到第 99 百分位 288 行。仓库原有 395/398 是早前开发库的读数。合成负例覆盖空分母、读取期间库更换、80% 和 95% 两边、两槽与三槽两行、重复起点、缺校准和下游读表。94,999/100,000 即使显示为 95.00%，仍按中档处理。

〔观测〕[顺序表](../fixtures/file_structure.tsv)的原版与复原端比较仍为 §157 的 130/136 个相邻对一致。S/W 共 1,285 对中的 31 个逆序对仍都存在锚行跨度重叠。[五端调用](../fixtures/method_boundaries.tsv)复算与 §164 相同。自对照与两版间顺序统计各有分母，都不衡量项目完成率。

复算时固定同一版源码和本地开发库，勿并发更新。`P` 为装有 Capstone 的 Python，`L` 为使用 `gdext-bindings` 编译、带调试信息且保留符号的开发库。重生成时才把 `check` 改为 `build`，随后仍需比表。

```bash
"$P" -B re/tools/test_file_structure.py
"$P" -B re/tools/file_structure.py check --ours-so "$L"
"$P" -B re/tools/method_boundaries.py --check
```

## 513. 分词替换和前缀选根

〔观测〕[分词探针](../tools/lexer_replace.py)在正则构造前截断。Linux `0x4ed670` 的两次替换调用点为 `0x4ed7ed`、`0x4ed850`，Android 从 `0x446c4c` 进入。两份原件与四份新 Linux 库各 13 例均先替换 `pi`、释放原输入，再替换 `π`、释放中间串。两次都能在输入的原槽见到新缓冲。旧库先完成两次替换，随后按相反顺序释放，两次均未写回原槽。现将两步赋值分开。[分词内容](03-function-language.md#2-预处理与分词0x4ed670)不变。

〔观测〕下文的 12 份原件包括 Linux、Android、Windows 2.0.60、早期 Windows 和 Mac 2.0.53、54、57、60 的双架构切片。旧库均取 `6b40282b` 对应的源码，六个常规构建为 Linux 普通及录像版、Rust 1.96.0 的 legacy 与 v0、Android ARM64 和 Windows GNU x64。除两份 1.96 外均用 Rust 1.99.1。原件跨版本相同的部分仅覆盖所列路径。

〔观测〕[选根探针](../tools/polish_spans.py)检查 Linux `0x4f5450` 的下标边。扫描处 `0x4f54fa` 对应原文件 `116:55`，取根处 `0x4f5621` 对应 `36:52`。同层比较保留候选引用和索引，写出长度 `0x4f54ac` 后在 `0x4f54b0` 重读根标签。13 式每份写出 50 项，原件和六份新库均有 39 次递归入口、50 次重读。旧库 29 次入口、0 次重读。旧库将乘除及幂的十个右支做成循环，计算仍执行。

〔观测〕另在首项写出时改模拟器输入，只改变根标签。`x+y` 的根换成变量时仅留下已写的 `+`，换成负号或平方根时留下 `+ y`。在缺左操作数的 `+ x` 与 `* x` 之间交换根标签，加法仍补零，乘法仍不补。五个干预说明一元和叶子判断用重读值，二元补零用写出前的值。无真实游戏并发修改输入的证据。

〔逐位〕[扩大样本](../tools/polish_extra.py)从 Linux 与 Android 原版解析 174 式，共 1,990 个中缀词元。每份原件、新旧库各自产生 1,429 个前缀词元，标签与常量位型相同。〔观测〕每份原件与新库均为 1,167 次入口、1,424 次重读，另 5 项是补零。各式的入口区间、写入长度、深度和重读下标也相符。旧库各 870 次入口、0 次重读。预留输出容量，未检扩容。〔推断〕按行号先后拆出后置的 `root_index`，用独占借用保留选中项，另存入栈副本。仅改为共享借用的试编未复现全部重读。原方法名、借用写法和优化前的拆分仍未知。

## 514. 递归求值器和单词元调用

〔观测〕[入口与游标](../tools/parser_boundaries.py)复核 §512 的共享位置。Linux `0x4eb9d0` 读 `RDI+16` 的长度及 `RDI+8` 的数据指针，`RSI` 指向游标。Windows 2.0.60 `0x18002cbd0` 读 `RCX` 指向的三字向量，坐标在 `XMM1..3`，游标地址在入口 `RSP+40`。每次递归都复用游标。〔逐位〕每库九例含越界、负零、只消费一棵树和右操作数不足，12 原件与六新库的结果位型、最终游标均同。旧库传切片和单独长度，结果仍同。〔推断〕改成 `&self` 和末尾 `&mut usize`。单凭三字布局不能区分接收者和 `&Vec<FunctionToken>`。

〔逐位〕[算子独立对照](../tools/token_dispatch.py)依次调用 `X Y DY ADD SUBTRACT`。给五个数 `9, 3, 4, 1, 2`，早期 Windows `0x1800944e0` 返回 `9, 3, 4, 3, -1`。其余 11 份原件只用头两个操作数，返回 `0, 0, 0, 12, 6`。〔观测〕下表数的是**进入独立算子**的次数。递归样本为 `(x-y)+dy`，折叠样本为负号、平方根、绝对值各一式和加减乘除各一式。

| 构建 | 递归求值 | 一元折叠 | 二元折叠 |
|---|---:|---:|---:|
| 早期 Windows | 5 | 0 | 4 |
| 其余 11 份原件 | 0 | 0 | 4 |
| 旧 Linux 四库、旧 Windows GNU | 2 | 3 | 4 |
| 旧 Android | 0 | 0 | 4 |
| 新 Linux 四库、新 Android | 0 | 0 | 4 |
| 新 Windows GNU | 5 | 3 | 4 |

〔推断〕早期调用方、共享报错位置和折叠时的零坐标支持在源码统一传入词元、三个坐标与两个操作数。普通 `#[inline]` 提示在 Linux 四库和 Android 上重现折叠专用入口。去掉提示的同批试编在 Linux 为 5/3/4，Android 虽为 0/0/4 仍保留五个浮点形参。属性本身未知。Windows GNU 新库仍为全参入口，按 `--full` 单列，强行按目标检查会失败，见 [C-36](CONFLICTS.md)。

研究侧的切片包装、偏移接口和词法测试移至 `re/`。兼容切片入口会复制词元。采样、Godot 数学诊断和三个轨迹工具直接复用持有向量的函数对象。玩家库不引入这些研究接口。

## 515. 常量折叠的输出槽与打印时借用的值

〔观测〕[直调点](../tools/fold_callers.py)检查上列 12 份原件。每份可见三个自递归点，Linux `0x4ebbe0`、Android `0x44552c` 和八个 Mac 切片各四个外部直接调用点。Windows 各多一个 `simplify` 包装，目标版 `0x18002f520`、早期 `0x180094640` 均沿用 `RCX` 输出、`RDX` 输入，`R8` 指向置零的栈游标，返回 `RAX=RCX`。这里只数直接调用，未据此排除间接调用。

〔逐位〕[返回槽探针](../tools/fold_output.py)先以两组越界游标和不同哨兵判别写入位置，再跑九例，包含非零起点、剩余尾项、右支缺失和负零。12 份原件、四份新 Linux 库、新 Windows GNU 和两份新 Android 库各九例的终游标、向量头字段、词元标签和常量位型相同。指针按对应缓冲区比较。〔观测〕都不读原槽的旧向量头，完整写入 24 字节，递归子树另用输出槽。各有 19 次从空扩容、12 次释放和七份非空输出。早期 Windows 在缺右支时还调用一次零字节复制。分配、复制、释放处使用替身，未测系统分配器。

〔观测〕Android 和四份 ARM64 Mac 原件的四个外调均以 `X0/X1/X2` 传输出、输入、游标。NDK r27c API 24、Rust 1.99.1 编译同一份源码时，结果如下。两个 Android 输出约定反向指定均被探针拒绝。

| Android | 折叠入口 | 打印入口 | 输出、输入、游标 |
|---|---|---|---|
| 原版 | `0x44552c` | `0x445a38` | X0、X1、X2 |
| 同时产出 cdylib 和 rlib | `0x427fe8` | `0x42b530` | X8、X0、X1 |
| 只产出 cdylib | `0x3b1564` | `0x3b52b4` | X0、X1、X2 |

〔推断〕代码生成边界足以改变这里的寄存器。保留 `-> Vec<FunctionToken>` 和 `-> String`，不能仅凭第一个实参断定原版写了显式输出指针。也未由这两处推定所有原版编译选项。

〔逐位〕[常量引用](../tools/constant_arguments.py)与[跨平台打印](../tools/math_print_calls.py)核对 2.0.60 的 Linux `0x4ec160`、Android、Windows `0x18002d420`、Mac Intel `0x8dc60`、Mac ARM `0xb6c34`。每库 1,082 例，含旧表 1,049 例和 33 个边界例。每次正常返回的起止游标、容量和文本与原 Linux 相符。〔观测〕每库 5,164 次进入、4,552 次前进、5,158 次正常返回，另六次遇非法括号。共 19 个递归返回点，4,548 次新分配、4,596 次增长、3,471 次释放。新 Linux 四库、Android 与 Windows 各两种构建复核相同字段。打印、格式化与浮点 Display 执行实际机器码，分配器和普通内存操作在边界接管。

〔观测〕581 个常量的格式化参数都指向原词元的 `+8`。模拟器中仅在格式化前把 `x+2` 的常量改成 `42.25`，原件和新库均输出 `(x+42.25)`，游标 0 到 3，容量 16。四份旧 Linux 库传的是副本，仍输出 `(x+2.00)`，容量 8。现直接借用常量。这个干预仅区分引用与副本，未声称真实游玩会改输入。

在已配置 Android 交叉链接的环境中，先以常规命令保存产物为 `A`，再以以下命令单独产出 `AC`。`W`、`WC` 为 Windows GNU 的两种产物，`L`、`OLD` 为相应的新旧 Linux 库，`P` 指仓库虚拟环境 Python。

```bash
cargo rustc --locked --offline --release -p gw2-rebuild --no-default-features --features player-build --lib --crate-type cdylib --target aarch64-linux-android
"$P" re/tools/fold_output.py --check --player "$L" --player "$AC" --player "$W" --sret "$A"
"$P" re/tools/fold_callers.py --check --arm-x8 "$A" --arm-x0 "$AC"
"$P" re/tools/constant_arguments.py --check --player "$L" --previous "$OLD"
"$P" re/tools/math_print_calls.py --check --arm-x8 "$A" --arm-x0 "$AC" --win "$W" --win "$WC"
```

## 516. 求值接口切换后的原生数值复核

〔逐位〕[Linux 同进程](../tools/linux_math_probe.py)按各自游标及向量约定调用原库与四对新旧发布库。宿主每对 30,106/30,106 项结果位型相同。〔观测〕另传 `--libm231` 时，八份普通玩家库均因 libm 缺 `GLIBC_2.38` 装载失败，不能算旧运行库通过。仅对原库比较宿主和 sniper 2.31 有 10 项差异，cos 2、tan 4、exp 2、pow 2。旧目标的单独链接方法见 §361。

〔逐位〕[Windows 玩家 DLL](../tools/windows_player_math.py)以异常表长度和序言特征共同检查入口，旧切片版长 370 字节，新向量版 RVA `0x108650` 长 263 字节。Wine 中分两次装入原版与相应玩家 DLL。x87 控制字 `0x027f`、`0x037f` 下每次均为 30,106/30,106 位型相同。〔观测〕归档与本次原版的输出仍有差异，如 `0x027f` 时 tan 72、ln 1、log10 66。此处未启动原生 Windows，未改变 [C-12](CONFLICTS.md) 的证据范围。

〔观测〕[Windows 轨迹适配器](../tools/windows_path_probe.rs)先前只回传结果，70 个历史表达式恰好都会吃满词元。现在另取实际游标并固定三张输入表的行数和输入列摘要。追加标签 `[5,2,1]`，以 `x=-0.0,y=7.5,dy=-3.0` 求值，原版和新适配器都给 `+3.0`，游标停在 2，最后的 `y` 未读。

〔逐位〕同一 Wine 进程对拍的 70 项求值与游标、104 项化简有效字段、224 条轨迹相符。`J03/J08/K01` 的无载荷变体残留字节不同，不能称整块内存相同。原 DLL 与既有 Windows 轨迹表不同的零基行号为 208、209、210、211、215、219、223。仅记录偏差，未回写表。

〔观测〕同样只生成 cdylib 时，Windows GNU 新玩家库的 `0x1800f49c0` 只保留两个坐标，`R9` 传游标。九例按 `dy=+0` 的特殊对照成立，按常规三坐标接口会失败。`parser_boundaries.py --windows-xy` 将其分列，原生玩家探针拒绝此入口。〔推断〕玩家侧实际递归树的外部调用传零，优化可能消去第三坐标，不能凭此删除源码中的 `dy`。

延续 §515 的路径变量。原生 Windows 命令在相应系统或 Wine 内运行，`game.dll` 为原件，`x87_control.dll` 由 `re/tests/support/windows_x87.rs` 构建。

```bash
"$P" re/tools/parser_boundaries.py --check --player "$L" --previous "$OLD" --windows-xy "$WC"
"$P" re/tools/linux_math_probe.py --check --candidate "$L" --expect-abi vec
"$P" re/tools/linux_math_probe.py --check --candidate "$OLD" --expect-abi slice
python re/tools/windows_player_math.py --check --original game.dll --player vec.dll --x87 x87_control.dll --expect-abi vec
python re/tools/windows_path_probe.py --original game.dll --candidate windows_path_probe.dll --check-fields --report report.json
```

## 517. 队列内联和客户端借用检查的漏报

〔观测〕[队列探针](../tools/result_lifetime_oracle.py)原先直接观察原版 `0x3d3530` 对应的调用，遇到内联时漏记一条。Linux 1.96.0 以 `-C symbol-mangling-version=v0` 构建本批玩家库时，下列三处先改长度再写事件内容。激活样本中提前读槽会读到上一次的 61，实际写入的是 36。

| 函数管理器事件 | 长度写入 | 归还独占借用 |
|---|---|---|
| 35 函数 | `0x4bc7e9` | `0x4bc83c` |
| 37 轨迹点 | `0x4bcf31` | `0x4bcf89` |
| 36 激活 | `0x4bd35d` | `0x4bd3ad` |

〔观测〕保留直接入口。仅在玩家库的三个指定方法内允许额外一次入队，归还时核对方法范围、借用字、队列头、缓冲开关和事件号，再按原有路径记录字段与借用状态。普通、录像、1.96 v0 三库重跑[尾部](../tools/result_path_tail.py)的七例 46 步、结算和[回合](../tools/turn_lifetime_oracle.py)的 20 份名单 120 轮。[内联专测](../tools/result_queue_controls.py)须见三种各两次，七个破坏样本均在指定条件被拒绝，未内联的普通库不能充当内联正例。

〔观测〕[游玩面板](../tools/play_text_scene.py)的录像版在 `0x43c7f9` 取面板，`0x43c810` 写入独占状态，`0x43c818` 先计算到 R14，`0x43c81c` 才送入 RDI，`0x43c81f` 调用。兼容直接计算和经寄存器传递，核对同一对象的取得、交接、归还。实跑八个面板状态，91 次标签调用含六次公式，另 38 次录制标签调用含两次录像和一次截图。静态抽查的旧写法与新写法共拒绝 21 个变异。

〔观测〕[LAN 轮询](../tools/lan_tick_return.py)的直接调用会把接收者放在 RBX、R14 或 R15。原探针只认 RBX，旧 Linux 库也能复现误判。现核对同一基址、字段偏移和精确跳过调用的条件分支。[进房](../tools/lan_join_pair.py)在旧 1.96 v0 库 `0x4ca775` 先解引用缓存，而新库 `0x3b0abc` 直接传缓存地址，由专属 `Storage::get_mut` 在 `0x4c2923` 解引用。两种都须找到唯一交接点，核对缓存和所指对象。三种构建各复核 23 个帧和回调，另有轮询 22 个、进房原件四个及玩家五个变异被拒。Godot 绑定与网络交接为替身，未连接公网房间。

使用带符号的上述 v0 玩家库 `V`，装有录像库的已导入客户端目录 `VIDEO` 和 §482 调整前的 `7723dcb2` 同档库 `LATE`。

```bash
for t in result_lifetime_oracle turn_lifetime_oracle result_queue_controls; do
    "$P" re/tools/$t.py --check --player "$V"
done
"$P" re/tools/result_path_tail.py --check --trace --previous "$LATE" --player "$V"
"$P" re/tools/lan_tick_return.py --check --player "$V"
"$P" re/tools/lan_join_pair.py --check --negative --player "$V"
"$P" re/tools/play_text_scene.py --check --client "$VIDEO"
```

## 518. Linux 数学调用的链接目标

〔观测〕在 `61cbb1f7` 的无 `re/` 玩家归档内，只将 `compat/math/elf_math.rs` 换为文件末尾已有的 `ln/exp/powf` 路径。保留锁文件（SHA-256 `5ab6ca5e9b0ed743dca91f0559c00e5c93edf50ae3fd1955d70e933aaf251761`）和 Rust 1.96.0 `ac68faa20`。普通版用本机链接器做对照。四组 Zig 0.13.0 目标各有独立的编译目录，分别构建普通版和录像版。每份都核对了依赖文件。Linux 2.0.60 原库的 `.comment` 有 clang 和 LLD 21.1.0，本次 Zig 产物为 18.1.6。

| 链接目标 | 整库最高 GLIBC 导入 | log、exp、pow | expf、logf | 宿主 / sniper 每份求值差数 |
| --- | --- | --- | --- | --- |
| 原库 | 2.17 | 2.2.5 | 2.2.5 | 两边各自的基准 |
| 2.17 | 2.17 | 2.2.5 | 2.2.5 | 0 / 0 |
| 2.28 | 2.28 | 2.2.5 | 2.27 | 0 / 0 |
| 2.29 | 2.29 | 2.29 | 2.27 | 1,432 / 1,432 |
| 2.31 | 2.30 | 2.29 | 2.27 | 1,432 / 1,432 |
| 宿主默认 | 2.34 | 2.29 | 2.27 | 1,432 / 未测 |

〔观测〕普通版共 9 个数学导入，录像版和原库多 `logf` 一项。四组 Zig 的 `DT_NEEDED` 集合与原库相同，顺序不同。2.28 的求值结果相同，但单精度导入已经变化。

〔逐位〕分别在同一进程内装入原库和候选，按实际绑定地址复查 `libm`。宿主用 glibc 2.44，另一组在独立装载命名空间内用 Steam Runtime sniper 的 `libm-2.31.so`。每次对拍 30,106 项，包括 NaN 位型。所有负控差异都在 `ln`，原库 `7ff8000000000000`，候选 `fff8000000000000`。换运行库后原库自身有 10 项不同，分布为 cos 2、tan 4、exp 2、pow 2。只替换了数学库，未启动完整 Steam 环境。

〔推断〕指定较早的 glibc 链接目标可在这个环境省去求值器显式选版本的代码。仅换 Rust 版本不足以固定目标，现有玩家构建仍保留适配。〔未知〕原版的 sysroot 和完整链接参数。

复算时 `D` 指向不存在的构建目录，`GW2_RUST_BIN`、`ZIG`、`CARGO_HOME` 与 `LIBM231` 分别指向上述 Rust 的 bin、Zig 可执行文件、已缓存依赖的 Cargo 目录和 sniper 数学库。历史对照用该提交的玩家源文件与本节的工具。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/linux_abi_repro.py --build "$D" --matrix --jobs 8
"$P" -B re/tools/linux_abi_repro.py --check "$D" --matrix
for target in 217 228 229 231; do
  mode=(--check)
  if [[ $target = 229 || $target = 231 ]]; then mode=(--expect-ln-sign 1432); fi
  for kind in plain full; do
    "$P" -B re/tools/linux_math_probe.py --candidate "$D/$kind-glibc$target.so" \
      --expect-abi vec --libm231 "$LIBM231" "${mode[@]}"
  done
done
"$P" -B re/tools/linux_math_probe.py --candidate "$D/plain-native.so" --expect-abi vec --expect-ln-sign 1432
```

〔观测〕负控模式只验指定方向、类型和数量的差异。把数量少报一项、拿 2.17 冒充负控、拿宿主默认库做等值检查均失败。缺库或不匹配的绑定也不能计为通过。

## 519. 求值与采样分别绑定的数学符号

〔观测〕[调用点检查](../tools/linux_libm_sites.py)按重定位索引核对库名，再追踪 RIP 引用、PLT 跳转、寄存器装载和间接调用。原库阳性槽 `0x9bac98` 有两处引用。采样入口 `0x4625b0` 在 `0x4625dc` 取 `0x9bbeb8` 到 R13，在 `0x4626ca` 取 `0x9bbec0` 到 R15。实际调用在 `0x46268e`（exp）和 `0x46272c/0x46274a`（log）。仅找直接通过槽调用的指令会漏掉三处。

〔观测〕用两个 257 项表的全部字节识别采样角色，用递归边和化简调用单词元函数的关系区分 `0x4eb920/0x4eb9d0/0x4ebbe0`。原库有 9 处调用同一采样入口，障碍 2、补叶 1、微调 4、随机区域 2。`61cbb1f7` 本机 Rust 1.99.1 和 1.96.0 的普通玩家库各有两个采样入口，分别有 2 和 6 处调用。这里数静态调用点，采样的具体泛型归属需要额外证据。

| 产物 | 求值和化简的 log、exp、pow | 采样的 log、exp |
| --- | --- | --- |
| 原库和 §518 的 2.17、2.28 | 2.2.5 | 2.2.5 |
| 保留适配的两个玩家库 | 2.2.5 | 2.29 |
| §518 的宿主默认、2.29、2.31 | 2.29 | 2.29 |

〔观测〕Capstone 5.0.7 将部分 RIP 相对寻址的四字节位移报成两字节。上述 12 份 ELF 中，71 个参与指纹比较的函数共有 2,739 处 RIP 引用，误报 72 处（47 条 andpd、24 条 xorpd、1 条 movd）。原库占 5 处。现在按 ModR/M 与指令字节核实有符号 disp32，只清这四个字节，保留尾部立即数与非 RIP 偏移。48 个内部指纹改变，重算的符号、调用点及归属输出与修改前逐字节相同。

复算时 `P99` 和 `P96` 为上述保留适配的两份普通玩家库。首份原库由脚本加载。替换符号提供者、重定位、槽覆盖、寄存器调用、表和预期版本组合的六个反例均被拒绝。

```bash
"$P" -B re/tools/linux_libm_sites.py --negative \
  --expect mixed,mixed,modern,legacy,legacy,legacy,legacy,modern,modern,modern,modern \
  "$P99" "$P96" "$D/plain-native.so" "$D"/{plain,full}-glibc217.so "$D"/{plain,full}-glibc228.so \
  "$D"/{plain,full}-glibc229.so "$D"/{plain,full}-glibc231.so
```

## 520. 更换数学库怎样改变正态采样的耗字数

〔逐位〕[正态探针](../tools/normal_libm.py)在原版 Linux `0x4625b0` 执行机器码，只向取字边界供给指定字流，并分别把 exp、log 接到两份固定哈希的数学库。每份库都核对 `GLIBC_2.2.5` 与 `GLIBC_2.29` 两个版本。在同一库内，这两版对本节样本的调用参数、返回值、比较数、耗字路径及最终值均相同。

〔逐位〕`normal_truth.jsonl` 的 1,035 个样本合计调用 exp 769 次、log 40 次。换库后零基第 655–657、928–930 项各有一次 exp 返回位型改变。所有样本耗字路径和最终位型仍相同。另构造了三个会改变输出的边界输入。下表为十六进制 u64 随机字，`H` 为 `8000000000000000`。每次 x 抽桶，f 检查楔区，a、b 是尾部抽样，每个字母消耗一字。

| 输入顺序 | 宿主 glibc 2.44 | sniper 2.31 |
| --- | --- | --- |
| `ff6f272461063002 e6d0e640d2ef8000 H` | xf，`400b78e5554c3724` | xfx，正零 |
| `ffffffffffffff00 0447070100000000 0` | xab，`4013187febdb4231` | xab，`4013187febdb4230` |
| `ffffffffffffff00 0447070100000000 88c2b81c39db2000 H H` | xabab，`400ec02f6557a0a0` | xab，`4013187febdb4230` |

〔逐位〕第一例在 `0x4626ab` 比较。宿主 exp 为 `3f66866a1b63b04d`，高于另一个操作数 `3f66866a1b63b04c`。旧库刚好相等，转入重抽。后两例首次 log 输入 `3f911c1c04000020`，宿主返回 `c0105e0621732642`，旧库末位为 1。第三例在 `0x462762` 的一边是相等，另一边重抽尾部。探针还检查了两个分支门限两侧的输入。额外输出的乘 10.2 仅为数值换算。

〔未知〕未在真局中观察到这些合成字流，也未将其对应到某个种子。不能据此认定回放分歧的成因或估计发生率。

```bash
"$P" -B re/tools/normal_oracle.py --check
"$P" -B re/tools/normal_libm.py --check --libm231 "$LIBM231"
```

## 521. 正态采样入口与有符号零

〔观测〕Linux `0x4625b0` 只返回标准分 z。两张 257 项表逐字节符合 `rand_distr 0.4.3`。障碍数量和半径分别在 `0x3f1e7d/0x3f1f66` 调用后执行乘 7 加 15 和乘 1.6 加 2.6。[G6 第 089 项](../fixtures/audit194_g6_libs.tsv)据此保留采样角色，撤去 Linux 具体泛型名。该入口仍归第三方库，未改变分类总数。

〔观测〕同一份玩家源码用 Rust 1.99.1 分别编译普通版和录像版。前者保留 `StandardNormal`，调用方乘加。后者保留 `Normal<f64>`，在采样入口内乘加。Rust 1.96.0 的普通版用两种符号格式均保留 `StandardNormal`。静态检查四份新库的 9 个调用点均指向本库同一入口，求值和采样的符号版本仍分开，见 §519。

| 原件 | 取标准分后再由调用方乘加 | 采样入口内乘加 |
| --- | --- | --- |
| Linux、Android 2.0.60 | Linux `0x4625b0` | Android `0x43b9d4` |
| macOS 2.0.53 和 2.0.54 | 两版 Intel 及 2.0.54 ARM | 2.0.53 ARM |
| macOS 2.0.57 和 2.0.60 | ARM，两版分别为 `0xc53dc/0x8172c` | Intel，两版分别为 `0x13f810/0x8c2d0` |
| Windows x64 | 早期样本 `0x137710` | 2.0.60 `0x49ba0` |

〔观测〕[Windows 探针](../tools/windows_normal_sites.py)核对 COFF 名字、`.pdata` 区间和直接调用。2.0.60 的 9 个游戏调用点传入均值与标准差，`0x49e3b/0x49e40` 顺次乘、加。早期样本另有两处库内调用，游戏侧 9 处使用标准分。单看乘加所在位置不能还原作者写法。〔推断〕普通玩家采用 `Normal::new(...).unwrap().sample(&mut thread_rng())`。〔未知〕原始构造表达式以及取句柄用的是 `Default` 还是 `thread_rng`。

〔逐位〕[跨平台采样探针](../tools/normal_sites.py)给 Linux、Android 和四版双架构 Mac 各 6 条路径，每条分别在标准分快速返回处观察正零、注入负零或注入 −0.25。共 180 例。对直接生成常数的 5 条路径，负零经过乘 10.2 加正零后均为正零。旧玩家 `61cbb1f7` 的同一输入返回 `8000000000000000`，四份新库均为 `0000000000000000`。缩放已有常数时先加 1，两种零均得到 1。另在两份 Windows 原件各核对 24 例和省略加零的对照，未干预的非零样本均为 `bfed3bb48209ad33`，替换值均为 `c022a2dcac7fc4d0`。

〔未知〕零符号试验在模拟器内干预中间值，未证明真实采样会给出负零。此项不覆盖 Windows 原生 TLS 或完整棋盘。拒绝采样另见 §520。

## 522. 词元写入和临时随机数句柄

〔观测〕[原版 Linux 调用顺序](../tools/normal_lifetime.py)如下，地址按执行先后排列。这里的归还是临时引用计数下降，线程随机流仍存在。

| 路径 | 调用采样入口 | 第一处相关写入与归还 |
| --- | --- | --- |
| 补常数叶子 | `0x4ee269` | 归还 `0x4ee281`，再写 `0x4ee195` |
| X 前插入常数 | `0x4ee87c` | 写 `0x4ee8f3`，再归还 `0x4ee903` |
| Y 前插入常数 | `0x4eebfa` | 写 `0x4eec72`，再归还 `0x4eec84` |
| 缩放原值 | `0x4eeb97` | 写 `0x4eebc7`，再归还 `0x4eebd1` |
| 替换常数 | `0x4eed3b` | 写 `0x4eed69`，再归还 `0x4eed73` |
| 生成片段 | `0x4ef063 / 0x4ef1d7` | 长度和常数分别在 `0x4ef073 / 0x4ef1ef` 归还，常数随后写在 `0x4ef106` |

〔观测〕Windows 两版、Android 和四版双架构 Mac 的相同微调路径也先写后归还。补叶及片段常数在归还后写入。旧玩家把所有采样放在独立函数内，微调时提前释放了句柄。玩家端现在把采样表达式保留到每条赋值或插入语句末。测试端对标准分用 `from_zscore`，对已经记录的最终样本只读取一次。

〔逐位〕Linux 直接执行 15 次，累计 91 个 u32、63 次句柄获取、17 次采样、10 次扩容、12 次搬移。按常数有效位、标签、长度、容量、随机游标以及操作序列比较。四份旧库在 11 条微调路径均早归还，四份新库均与原件相同。移动归还位置、漏掉一次获取、改变一次采样表读取的 45 条反例均被拒绝。未使用的枚举载荷不比较位型。

## 523. 变量微调的两次插入

〔观测〕Linux `0x4ee720` 与 Android `0x4478bc` 的十个 `panic::Location` 均落在 `src/math_function.rs`，行列两端相同。Linux 对应的十个重定位记录自 `0x95fed8` 开始，Android 自 `0x8540f0` 开始，间隔 24 字节。

| 操作 | 第一处 | 乘 | 除 | 加 |
| --- | --- | --- | --- | --- |
| X | 458:41 | 461:49 | 463:49 | 466:45 |
| Y | 470:41 | 473:49 | 475:49 | 478:45 |

〔观测〕常数替换与缩放各自赋值，分别为 452:44 和 454:44。变量先插常数，再取一字。最高位为零则在同一位置插加号，否则再取一字，最高位为一插乘号，为零插除号。`61cbb1f7` 的两种赋值合并，两个变量共用一次常数插入和一次运算符插入，另有一次 `unwrap`。改成独立的赋值及插入语句后，两份 Rust 1.99.1 库的 10 点相对行列与原件一致。绝对行号与缩进未对齐。

〔观测〕原件计数和定位分两趟。只在模拟器中于取下标后将唯一的 X 改为 ADD，Linux `0x4ee7e8` 之后走 `0x4ee867`，Android `0x447928` 之后走 `0x44798c`，回到第 0 项按 X 处理。两份原件和四份新库均用 5 个 u32，输出标签 `[3,17,3]` 且常数为正零。〔未知〕正常 Rust 借用下未见两趟之间叶子变动。该干预只用于辨认控制流。

〔逐位〕[微调检查](../tools/fine_sites.py)向五份 2.0.60 原件和前后各四份 Linux 玩家库分别给 26 例，包括无叶、64 位下标和两次符号位选择。预留容量 8 时的地址、容量、长度、标签、有效常数位和用字量均满足预期。旧库也符合这些正常输入，需要单独检查源码定位与引用时序。

## 524. 第二次插入的索引检查与容量判断

〔观测〕对 X 和 Y 的加、除、乘分别设置初始容量 1、2、3。原版与四份新库每份 18 次，先右移 16 字节，再右移 32 字节。容量为 1 时第一次插入扩到 4，为 2 时第二次扩到 4，为 3 时保持原容量。各库均有 6 条第二次扩容分支。每份库各有 3 条反例，互换检查数、合并扩容点、合并搬移点均被拒绝。

| Linux 产物 | 微调入口 | 定位记录 | 不同扩容调用点 | 不同搬移调用点 |
| --- | --- | --- | --- | --- |
| 原件 | `0x4ee720` | 10 | 8 | 5 |
| Rust 1.99.1 普通 | `0x3e3fd0` | 10 | 8 | 5 |
| Rust 1.99.1 录像 | `0x483910` | 10 | 8 | 5 |
| Rust 1.96.0 普通 | `0x4ff800` | 4 | 8 | 7 |
| Rust 1.96.0 普通、v0 符号 | `0x50a650` | 4 | 8 | 7 |

〔观测〕以 X 加法为例。原件 `0x4ee9a2` 重读长度，`0x4ee9a9` 检查索引，再检查容量。1.96.0 普通版 `0x4ffb31` 已检查第一次插入的下标，`0x4ffbaf` 算出新长度并保留在 R13，`0x4ffbd9` 直接与容量比较。六个运算符插入点均省掉了第二次索引检查。调用方仍有六处扩容调用。〔未知〕具体由哪个优化阶段造成，原版还使用了哪些编译选项。不能把只有 4 个定位点的对照算作与原版 10 点相同。

复算时 `DEBUG_SO` 指向启用 `gdext-bindings` 的开发库，其余用未剥离的本地 release 库。`P99`、`V99` 分别是 1.99.1 普通和录像玩家版，`P96`、`Z96` 分别为 1.96.0 普通和同配置加 `-C symbol-mangling-version=v0`。`OLD` 为 `61cbb1f7` 普通版，采样注入只接受哈希前缀 `75fc51b2` 对应的完整固定哈希。旧库用于反例，可省略 `--previous`。额外复查了 128 条变异与 512 条创建夹具。`randomizer_rng.py` 的具名检查只列三份能保留所需泛型名的产物。

```bash
P=.reference/venv/bin/python
libs=(--player "$P99" --player "$V99" --player "$P96" --player "$Z96")
"$P" -B re/tools/normal_sites.py --check --previous "$OLD" "${libs[@]}"
"$P" -B re/tools/windows_normal_sites.py --check
"$P" -B re/tools/normal_lifetime.py --check --negative --previous "$OLD" "${libs[@]}"
"$P" -B re/tools/fine_sites.py --check --growth --previous "$OLD" \
  --player "$P99" --player "$V99" --reduced "$P96" --reduced "$Z96"
"$P" -B re/tools/randomizer_rng.py --check --negative --player "$P99" --player "$V99" --player "$Z96"
"$P" -B re/tools/function_mutation.py --check --library "$DEBUG_SO"
"$P" -B re/tools/function_creation.py --check --history
```

## 525. Windows 发行库的编译器与代码分组

〔观测〕[静态复核](../tools/windows_codegen.py)先检查两个私有 DLL 的 SHA-256。2.0.60 的 `.rdata` 中有 333 处 Rust 库路径，分别来自 core、std、alloc、std_detect 的 108、131、93、1 处，均含 `ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96`。首处 RVA `0x14c88fc`。本机 Rust 1.96.0 发行清单对应 `ac68faa20`。另有 28 处生成文件路径含 `target/x86_64-pc-windows-gnu/release/build/`，其中 godot-ffi 24 处、godot-core 4 处。PE 链接器版本字段为 2.41。

〔观测〕按 COFF 的 `.text` 节定义及辅助记录的尺寸划分相邻输入。开头两块有 CRT 入口，随后 16 块在 `[0x1390,0x1e314a)` 内，下一块仅 5 个分配相关入口。含 `graphwarrust` 的 1,760 条函数符号记录全在中间这 16 块内，包括泛型实例，未去重。每块均有一组互异的 `.llvm.` 数字后缀。`evaluate_token / evaluate_recursive / simplify_recursive / mutate_fine_tune` 分别在 `0x2cab0 / 0x2cbd0 / 0x2ce80 / 0x2fba0`，同属 `[0x24d50,0x49223)`。首项是局部符号，其余三项为外部符号。

〔观测〕旧对照 `early2026` 的 249 处库路径含另一提交 `129f3b9964af4d4a709d1383930ade12dfe7c081`。同口径的 16 块中仅 15 块有上述后缀，1,932 条项目相关记录中，四个入口都是外部符号。该样本名沿用归档名，不据此推断构建日期。

〔推断〕2.0.60 适合用 16 个编译单元与本地 ThinLTO 做对照。节分块、后缀及数学库中的同形片段仍不足以唯一确定 Cargo 配置、MinGW 发行包或链接命令。

```bash
"$P" -B re/tools/windows_codegen.py --check --rust-manifest "$R96/lib/rustlib/multirust-channel-manifest.toml"
```

## 526. 单词元调用在编译的哪一步消失

〔观测〕在 `f71874f8` 的独立玩家源码副本中，对 Windows GNU x64 使用 rustc 1.96.0、LLVM-MinGW 20240917 UCRT、release、默认双产物、无录像。同一棵树只替换数学包装。普通调用依次用 f64 的 `sin/cos/tan/log10/ln/exp/powf`，每个包装保留 `#[inline]`。双导入用 `raw-dylib` 从 MSVCRT 直接调用 `tan/log10`，另外五项仍用原适配实现。

| 16 个编译单元 | 递归处拒绝内联的成本 / 阈值 | 化简处的拒绝记录 | 递归、一元、二元实调 |
| --- | --- | --- | --- |
| 保留适配 | 790 / 325 | 775 / 325、780 / 45 | 5、3、4 |
| 双导入 | 700 / 325 | 685 / 325、690 / 45 | 5、3、4 |
| 双导入且其余五项禁止内联 | 390 / 325 | 375 / 325、380 / 45 | 5、3、4 |
| 普通调用 | 首轮后该调用消失 | 195 / 45 | 0、0、4 |

〔观测〕在这四份玩家库中，未优化 LLVM 位码的递归函数有 1 处调用，化简有 2 处。普通调用的首轮 `InlinerPass` 后仅剩二元化简的 1 处，递归和化简各新增一处 `llvm.sin.f64` 与 `llvm.cos.f64`。195 / 45 对应留下的调用。成本是 LLVM 估计值。〔逐位〕保留适配与普通调用两份诊断产物各自仅屏蔽 PE 时间戳四字节，即与各自未开启诊断的 DLL 全部字节相同。

〔观测〕在普通调用版分别指定 `-Ccodegen-units=1`、`-Clto=off` 时，实调保持 0、0、4，独立算子却仍读六个实参。默认构建与显式 `-Ccodegen-units=16` 均缩为词元与两个操作数。仅加 `--emit=mir` 时本机也变成单个编译单元，不能将该产物用作默认配置。`--full-fold-only` 专门验收保留六参但仅二元折叠调用的反例，关闭 LTO 后按符号、异常表和单条 ret 识别两种向量释放入口，执行库内原指令。上述两份均被 `--player` 拒绝。

可在每个隔离副本上执行以下命令。普通调用和保留适配在此配置下的两个符号名相同。将 `DLL` 指向本次输出，从 `deps` 中仅取本次项目的 16 份 `*.no-opt.bc`，用 `llvm-dis` 核对。IR 记录中另有跨单元导入的副本，勿将其重复计数。

```bash
set -o pipefail
build=(cargo rustc --locked --offline --release --lib --target x86_64-pc-windows-gnu --no-default-features --features player-build)
"${build[@]}"
names=$(nm --defined-only "$DLL" | awk '$3 ~ /math_function12MathFunction18(evaluate|simplify)_recursive17h/ {print $3}' | paste -sd,)
"${build[@]}" -- -Csave-temps=yes -Cllvm-args=-pass-remarks=inline -Cllvm-args=-pass-remarks-missed=inline \
  -Cllvm-args=-print-before=inline -Cllvm-args=-print-after=inline -Cllvm-args=-filter-print-funcs="$names" 2> inline.log
```

从研究仓库根目录对各次单独留存的产物复核，三个参数按上表及两个反例选择。

```bash
"$P" -B re/tools/token_dispatch.py --check --full "$ADAPTED" --player "$PLAIN" \
  --full-fold-only "$ONE_CGU" --full-fold-only "$NO_LTO"
```

## 527. Windows 数学提供者与同机结果

〔逐位〕每份玩家 DLL 用 [windows_player_math.py](../tools/windows_player_math.py) 先核对寄存器、栈和游标，再在同一进程执行 2.0.60 与候选的七个算子。每格给出 x87 控制字 `0x027f / 0x037f` 下与同机原件不同的条数，每档 30,106 条。Windows 11 客体版本 10.0.26300.0，msvcrt.dll 7.0.26100.10248，ucrtbase.dll 10.0.26100.10248。Wine 独立执行同一对文件。表中 1.99.1 用 `61cbb1f7` 一批，1.96.0 用 `f71874f8`，均为 Linux 交叉构建的无录像玩家库。

| Windows GNU x64 构建 | Windows 11 | Wine |
| --- | --- | --- |
| 两版本各自保留适配 | 0 / 0 | 0 / 0 |
| 两版本各自普通调用，LLVM-MinGW UCRT | 7,633 / 5,243 | 7,550 / 5,156 |
| 两版本各自普通调用，rust-lld 与便携 MinGW 归档 | 0 / 0 | 0 / 0 |
| 1.99.1 普通调用，`plain-os_ex` 与 `plain-slice` 各自 | 0 / 0 | 0 / 0 |
| 1.99.1 仅恢复普通 `log10` 调用，UCRT | 19 / 19 | 0 / 0 |
| 上一行额外传入单个 MSVCRT 导入库 | 0 / 0 | 0 / 0 |
| 1.99.1 双导入，另有禁止五项内联的独立副本 | 各 0 / 0 | 各 0 / 0 |

〔观测〕单独更换 `log10` 的两库均有 274 项导入，仅该函数的提供者不同。两边均保留其余六项适配。Windows 11 首轮按相同预期检查失败，按负对照重跑确认差异。真值表第 19,944 行的输入 `3fec50d34f9bc062` 在原件为 `bfab32d8af6fe2b1`，该机 UCRT 为 `bfab32d8af6fe2b2`。Wine 单独不能揭示这里的 19 项差异。`archive` 字段单列原件与历史机器的漂移，不能从两库的同机比较中扣除。

〔观测〕两套便携归档分别取 1.99.0 和 1.96.0 的 Windows GNU `rust-mingw`。按 1.96.0 链接映射核实 12 个数学成员，其中 `exp/log/pow/ldexp/__powi` 与 1.99.0 的成员描述不同。2.0.60 另有本地数学实现，不能只数 IAT。`tan/log10` 对应跳板为 `0x1374bd0/0x1374b78`。普通调用的 1.96.0 便携与 UCRT 对照虽然都达到 §526 的缩参和 0、0、4，数值结果仍分开。

〔逐位〕另查到 Godot 双精度投影 `create_fovy` 也用 `tan`。原件 RVA `0x990130`，先后在 `+0x24 / +0x2d` 调 `tan / atan`。1.99.1 双导入把该处 `tan` 也换到 MSVCRT，`atan` 仍到 UCRT。按角度 `i/16`（i 为 0、1、−17、−1440 及 2 至 2879），每个角度分别配宽高比 `1、16/9、9/16、4/3、3/4、0、−1`，以两个 f32 传入。原件和九份 1.99.1 对照每份每档 20,174 个 f32 返回值，在 Windows 11 和 Wine 上均相同。〔未知〕这组输入没有覆盖全部浮点值、编解码调用和其他 CRT 版本。

```bash
"$P" -B re/tools/windows_math_link.py --out "$NEW_DIR" --players "$MINGW_1990"
"$P" -B re/tools/windows_math_link.py --check --out "$NEW_DIR" --players "$MINGW_1990"
# 单项对照在只改 log10 函数体为 value.log10() 的临时源码内执行
printf 'LIBRARY msvcrt.dll\nEXPORTS\nlog10\n' > log10.def
llvm-dlltool -m i386:x86-64 -d log10.def -l liblog10_imports.a
"${build[@]}" -- -Lnative="$PWD" -lstatic=log10_imports
```

在可信的 Windows x64 本地测试目录，先准备 §516 的 x87 适配器和原版依赖。仅对两档都应有差异的负对照加 `--negative`。

```powershell
python -BI re\tools\windows_player_math.py --check --x87 x87_control.dll --player $DLL --expect-abi vec
```

## 528. Windows 便携工具链的三个无研究目录构建

〔观测〕从 `f71874f8` 独立导出玩家文件，45 个符号链接在客体中按普通文本签出。每次在 Windows 11 x64 的新目录解包同一份 520 文件源码与离线缓存，无 `re/`、历史客户端、构建目标或正版资源。七个下载包及 241 个 crates.io 归档核对哈希，三份 Git 裸缓存仅携带锁定提交的引用、对象与合成的空仓配置。另缺 10 个非本次依赖路径的归档。禁用客体网卡，使用便携 Rust 1.99.0、Godot 4.7.2、Python 3.14.11 和合成字体、图片、音频。验证脚本与原件放在源码外。

〔逐位〕每份构建都通过 `GW2_CLIENT_READY`。比较安装件、Cargo 产物、带回宿主的 DLL 三者 SHA-256，再对同一份库做 §527 的 Windows 11 实测和 §526 的调用检查。正式构建和双导入另核了 198 个工具链文件及常规构建的导入资源、精确依赖集合。普通数学对照省去 Windows 数学模块，按单独预期复核，不把它算作当时的正式构建。

| 变体 | DLL SHA-256 | src / compat / re | 同机差数 | 独立算子 |
| --- | --- | --- | --- | --- |
| 原样导出 | `c42ea6cfa26c83a8e4be6064b2adf4f8272d988f090d28433b825156919680c1` | 82 / 3 / 0 | 0 / 0 | 六参，5、3、4 |
| 只改为七项普通调用 | `5b38ef2be7a9ef4d94e73dc40f0e1e1878b555d4407044f2d04e33a62f8553b0` | 82 / 2 / 0 | 0 / 0 | 缩参，0、0、4 |
| 只换双导入 | `c2eb822236e8988b10ace95cea17797fe207b4bb2ad04869e1ad7afb0f398fab` | 82 / 3 / 0 | 0 / 0 | 六参，5、3、4 |

首次 PowerShell 启动脚本未取到子进程退出码，排除该轮。改用 `Start-Process -PassThru -Wait`，缺失退出码直接报错，重新从空目录构建。以下命令用现成的离线下载缓存和 Cargo 源。该项仅验证无录像构建与合成资源启动。原版数值对照另需私有 DLL 和 x87 适配器。

```powershell
.\build.cmd --portable --offline --build-only --fill-missing --fallback-font $Font
if ($LASTEXITCODE -ne 0) { throw "build failed" }
```

## 529. 求值的分支与尾跳

〔观测〕2.0.60 的递归入口先取词元并推进游标，再判断需要几个操作数。Linux `0x4eba00` 递增后依次用 `0x1fe20` 和 `0xe0007` 判断一元和叶子，二元自调点是 `0x4eba44`、`0x4eba66`，一元是 `0x4eba8c`。括号属于叶子，到第二次分派才进入错误路径。Linux 独立算子与递归求值在 `0x4eb923`、`0x4ebaad` 比较 17，Android 对应 `0x445210`、`0x4453ac`。两平台的两张正常分派表各有 18 项。只在错误分支保存供 `Debug` 使用的词元引用。Linux 三处 `panic_fmt` 共用 `0x95fe90`，Android 共用 `0x8540a8`，均指向 `src/math_function.rs:184:24`。第三处来自化简，未据此断言它在正常输入上能触发。

〔观测〕改动前的 `3c0a522c` 在正常路径也存下词元引用。用 §526 的 Windows GNU 普通数学调用配置逐项改变源码，记录独立算子和递归求值的 `.pdata` 长度，以及递归处七项数学运算的转移指令。

| 受控变化 | 独立 / 递归字节 | 七处转移 | 报错列 |
| --- | --- | --- | --- |
| 基线 | 278 / 508 | call | 45 |
| 只把括号臂改为 `_`，仍引用参数 | 288 / 517 | call | 18 |
| 在兜底臂绑定借用 | 288 / 798 | jmp | 24 |
| 再将递归取参改为穷举匹配 | 288 / 683 | jmp | 24 |
| 原件 `0x2cab0`、`0x2cbd0` | 288 / 683 | jmp | 24 |

〔逐位〕`eval_shape.py` 对 Windows 上表最后两行及 Linux 的两个入口分别比对。Linux 使用 rustc 1.96.0、无录像、仅生成 `cdylib`，原件 `0x4eb920`、`0x4eb9d0` 分别为 171、528 字节。每个函数只归零 14 处经解码确认的四字节位移，Linux 为 RIP 相对寻址，Windows 另含跨函数 `E8/E9`。位移位置、其余字节、18 项表相对函数首的偏移全部一致。内部跳转和自调不掩盖。另核七个数学目标、符号位和绝对值掩码、报错模板、定位和 20 个 `Debug` 名称。复原端报错列同为 24，行号为 258。对调 sin/cos、调换两种括号名或破坏掩码高半部均被拒绝。

〔观测〕Linux 同源码默认同时生成 `rlib` 和 `cdylib` 时为 171、550 字节。间接自调替代三处直接自调。Android ARM64 本机 rustc 1.99.1 双产物交叉构建为 200、592 字节，原件为 200、600 字节。对 Linux、Android 原件和新旧 ELF 的 20 个合法词元逐项执行至普通返回、数学入口或报错格式化处。新实现只在错误路径保存该引用，递归处七项数学运算均为尾跳。旧版也能通过 §514 的调用计数检查。

〔逐位〕Android 另用原件 `.comment` 指向的 rustc 1.96.0、NDK r27c 的 API 24 链接器重做对照。无录像双产物和仅 `cdylib` 两库均与原件 `0x44520c`、`0x4452d4` 的 200、600 字节相符。每个入口仅掩去三对 `ADRP/ADD`、一处 `ADR`、七处外跳 `B` 和一处 `BL` 的目标立即数。两张 18 项表的原始字节相同。数学目标按 PLT 指令与槽重定位逐项核实，另核 `Debug`、`panic_fmt`、模板和报错位置。此处只比较库内代码，未测设备运行。

〔逐位〕在本机 Wine 中重跑 §527 的两档、每档 30,106 行。保留适配的 rustc 1.96.0、1.99.1 两库以及 1.96.0 自带 MinGW 的普通调用对照各为零差异。UCRT 普通调用对照也通过上述 Windows 静态检查，但在 `0x027f`、`0x037f` 各有 7,550、5,156 行不同。与 Windows 11 的记录分列。换用实际链接库后必须重测数值。

〔推断〕兜底臂绑定和显式列举三类词元可以解释对照。另一个解引用写法也能复现两个函数体，无法唯一确定原作者写法。〔未知〕化简的其余指令、完整编译选项及其他发行配置。C-36 保持开放。

在仓库根运行。Linux 选择 Rust 1.96.0 并使用单独的构建目录。`PLAIN` 来自 §526 的普通调用实验，`ADAPTED` 保留原有适配。

```bash
cargo rustc --offline --locked --release -p gw2-rebuild --no-default-features --features player-build --lib --crate-type cdylib
"$P" -B re/tools/eval_shape.py --linux --check --player "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"
"$P" -B re/tools/eval_shape.py --check --player "$PLAIN"
"$P" -B re/tools/token_dispatch.py --check --player "$PLAIN" --full "$ADAPTED"
```

## 530. 变异时父代、切点与返回槽的顺序

〔观测〕在 §215 的 `00..1f` 连续流上追踪 2.0.60 的 `mutate_function`。入口为 Linux `0x4ee3a0`、Windows `0x2f820`、Android `0x4475fc`、macOS x86_64 `0x9b900` 与 arm64 `0xc33d4`。每次第一次读父代向量头时，随机流已取出本轮分支字。五份机器码各执行 128 次。

| 分支 | 次数 | 调用中实际读写 |
| --- | --- | --- |
| 微调 | 72 | 读父代，不读模式。微调方法直接写外层返回槽 |
| 替换 | 56 | 先读完父代头 24 字节，再读一次模式。父代为空 5 次，长 1 至 19 有 44 次，至少 20 有 7 次。`adjust_tokens` 写入独立的栈槽，返回后由变异方法填写外层槽 |

〔逐位〕在每份程序内部逐次比较，替换分支的修复结果与最终结果的向量头相同。跨程序比较有效词元、常量位型、父代及结果容量和游标，五份原件、`9511bca7` 的 Linux 三库及当前三库每份均消耗 1,565 个 u32，逐行相同。三种构建分别为普通玩家、带录像玩家与 Rust 1.96.0 的 v0 符号玩家。Linux 还比对了分支取字后的 128 份 `0x168` 字节状态、分配与释放轨迹和 51 次非空父代的除法现场。不跨库比较指针。

〔观测〕旧库 56 次均先读模式，修复方法直接写外层。第一次差异是第 2 次调用，父代只有 X。将替换分支收回变异方法并让修复结果先回到局部向量后，单项父代仍读两次模式。接管向量后复制模式，消除了重复读取，但第一个非空父代的两次除法看到游标 23、25，原件是 25、25。先取齐两个机器字再求余，三库均重现上述读写顺序。研究侧单测强制进入替换时只注入一次分支字，既有输入流和备用字不动。

〔逐位〕Linux 另以 19 个 EXP 后接 X 的满容量父代试 81 对切点字。`a` 取 0、1、4，`b` 取 0、1、2，两者各追加 18、19、20、2³²−1、2³²、2⁶⁴−1，取笛卡尔积。含分支字共五个 u32，流内起点覆盖 0、1、58、59。两次无符号除法均在消费五字后发生，删除半开区间 `[i, i + b % (20 - i))`，其中 `i = a % 20`。原件与本轮三个玩家库的除数、被除数和位宽逐次相符。32/32、32/64、64/32、64/64 各 49、14、14、4 次，共 32 种切点对，33 次空区间、48 次删除，末尾的 X 始终保留。

复核命令为 `.reference/venv/bin/python re/tools/mutation_order.py --check --references-only`。比较带完整方法符号的 Linux 玩家时去掉 `--references-only`，逐库传入 `--previous "$OLD_SO"` 或 `--player "$SO"`。缺少指定原件、方法无法定位或现场与预期不符均报错。〔推断〕局部移交与先取两字可解释上述差异。〔未知〕原作者如何书写局部绑定、不同编译选项下的指令次序及墙钟对限时搜索的影响。

## 531. Android 导入桩与位置键复核

〔观测〕以 2.0.60 的 Android arm64 和 Linux x86_64 库从头重算 [T87 定名](../fixtures/naming_android.tsv)。沿用[预注册判据](../fixtures/naming_android_plan.txt)。`d8240db1` 的提取器假定两端 `.plt` 都跳过 16 字节，并按重定位表顺序配名。用 `readelf -Wr` 的槽地址与桩内取址逐条核对，Linux 从 `0x94ecb0` 跳过 16 字节，55 项全符。Android 从 `0x844ca0` 跳过 32 字节才是第一个桩。旧表多了 `0x844cb0`，漏了末项 `0x845430` 的 `pthread_rwlock_rdlock`，120 项没有一项的地址与名字同时正确。

〔逐位〕新工具从桩内还原地址，按 `JUMP_SLOT` 查名，两端 120 与 55 项逐条相符。Android 同时核对 `ADRP x16`、`LDR x17`、`ADD x16` 与 `BR x17`，两个页内偏移必须相等。`0x844d70` 指向 `exp`，旧表写作 `log`。`0x844dd0` 经 `0x8afca8` 指向 `pow`，旧表写作 `malloc`。未识别的布局、重复或未匹配的槽都会报错。

〔观测〕仅改导入表，12,607 个 Android 起点中 2,452 个的导入集合改变，含 104 个游戏起点。C3 的 300 个对照中，按唯一命中、打平、唯一错计，导入项从 7、231、62 变为 32、209、59，复合项从 137、39、124 变为 153、39、108。Linux `0x3a54e0` 和 `0x3b6ed0` 的导入相似度由 0 变为 1。F 轴仍只提供旁证。

〔逐位〕Capstone 5.0.7 的 `ADR` 立即数已经是绝对目标。独立解码 Android `.text` 内 3,588 个该指令的有符号位移，目标全部吻合，其中 3,586 个地址位于本表使用的符号区间。过去再加一次 PC 会虚构有效的行号。`0x426440` 指向 `0x425c20`，误加后得到 `0x84c060`。`0x4bbe08` 指向 `0x3eef28`，误加后得到 `0x8aad30`。两处误算的地址恰好都存有真实的 `Location`。

〔观测〕页基址在读后才因寄存器写入失效。写 W 寄存器、跨调用的易失寄存器、带索引的加载及带移位的加减也需分别处理。例如 `0x3dca6c` 取页后，`0x3dca70` 已将 x9 改为页内地址，`0x3dca8c` 取 `[x9]` 时不能再按页首 `0x84c000` 解释。相对旧提取器，562 个 Android 区间的位置键集合变化，取得至少一个键的起点由 2,454 变为 2,984。分母外表变更 5 行，见 §247。F3 的候选名字列表在 Linux 14,812 个区间中有 275 处变化，均不在 527 个项目起点内。

〔观测〕179 个待命名起点的结论不变。R1 定名 52、R3 非游戏 21、R2 多名 105、R4 无具名引用 1。C1 同模块名字冲突 0，C2 唯一判定 289 项均与自身相符，C4 拒绝 296/327 个同模块假目标。另 31 对共享位置键。核对[已有名字](../fixtures/naming_android_verify.tsv)时按现有的 v2 优先规则取 312 条，另取 19 条 v1。旧表 A 区的 `0x3a2e10`、`0x3e2830`、`0x4500c0`、`0x465870` 使用过期名字，B 区保留了 37 个过期冲突。重算后 V1、V2、V3、V4、V5 各为 256、0、31、43、1，B 区为 0。正对照向 v1 独有和 v2 已覆盖的地址分别注入同址异名，均只报该处。展示位置键前先排序，末列无补证要求时填 `—`。

〔未知〕线性取址没有恢复完整的跨块数据流。预注册 D1 对漏检的保证不能直接沿用。遗漏另一候选的引用也可能使多名看似唯一。位置键共识无法单独证明源码边界、调用次序或行为。

〔逐位〕在 §529 的两款 Android 1.96.0 产物和 `d8240db1` 重编的同配置两库复核两个入口。每个入口只掩去 15 条寻址与分支指令的地址立即数。各 18 个词元落点、七个数学尾跳目标和 20 个 `Debug` 标签均与原件相符。1.99.1 的 592 字节递归入口被拒绝。局部修改复原库的 13 个反例均被拒绝，包括改动有效跳转目标、跳表、报错列以及自调点。未执行 Android 设备对照。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/naming_android.py all --check --rebuild
"$P" -B re/tools/naming_android.py verify --self-check
"$P" -BO re/tools/denom_locations.py --check
"$P" -BO re/tools/eval_shape.py --android --check --player "$ANDROID_PLAYER_SO"
```

## 532. 化简时先检查子树长度

〔观测〕`simplify_recursive` 先后生成左右子树。Linux 2.0.60 在 `0x4ebd92` 和 `0x4ebda2` 两次递归，返回后 `0x4ebda7` 才读左长，`0x4ebdb2` 读右长。只要其中一个长度不等于 1，就保留二元运算。两者都是单词元时，先后看左、右标签，仅两者都是常量才取两个值。这里的短路只减少读取，右子树照常递归，游标照常推进。

| 输入 | 最后一个子调用返回后，首次求值或增长前的读取 |
| --- | --- |
| `(-X)+3` | 左长 |
| `3+(-X)` | 左长、右长 |
| `X+3` | 左长、右长、左指针、左标签 |
| `9+3` | 左长、右长、左指针、左标签、右指针、右标签、左值、右值 |

〔观测〕2.0.60 入口为 Linux `0x4ebbe0`、Windows RVA `0x2ce80`、Android `0x44552c`、Intel Mac `0x8d730` 与 Apple Silicon `0xb679c`。另测 macOS 2.0.53、54、57 双架构。11 份原件均满足表中顺序。单条成对加载中的字段按地址列出，不细分其内部时序。§529 的求值边界保持不变。

〔观测〕`ba5204af` 的普通与录像 Linux 库、两种 Rust 1.96 Linux 库、Windows GNU 和 Android 库在 11 个二元样本均提前读了右指针。将两个切片的配对匹配改成先检查两长，再匹配首项，六份对应构建均重现原件读序。三个一元样本的读序未变。Windows GNU 适配构建在 `-3` 仍有一次独立的 `evaluate_token` 调用，原件为零，见 C-36。Android 玩家库用 X8 传返回槽，原件用 X0。

〔观测〕顶层输出向量头写全后，先释放有缓冲区的右子树，再释放左子树。原件和本次六库均保留一元、左追加、右追加三个扩容点，Linux 原件的调用返回位置依次为入口加 `0x462`、`0x487`、`0x4ac`。一份另编的 Windows 对照也有目标读序，但把交付移到分支外后先释放再交付，探针会拒绝它。新、旧读序相互错标也各自被拒绝。

〔逐位〕每份库均查 14 个输入的有效标签、常量位型、游标、长度、容量与源向量。二元运算缺右项或两项皆缺时，原有词元保留，没有补零。〔观测〕Unicorn 执行库内递归和折叠，分配、扩容、复制、释放在调用边界模拟。这里只比较有效字段和当前输入的读写，未比较指针值、无效载荷或系统分配器。

复跑 `.reference/venv/bin/python -B re/tools/fold_child_order.py --check`。当前构建追加 `--player LIB`，用 X8 的 ARM64 构建追加 `--sret LIB`。旧读序分别用 `--previous LIB` 与 `--previous-sret LIB`。每项可多次指定，`--json 新文件` 保留逐例读取偏移与结果。返回槽另跑 `fold_output.py --check`。

## 533. 事件分派、布局查询与采样的诊断边界

### 533.1. 分派和丢弃都在循环内

〔观测〕Linux 2.0.60 的 `GraphwarEventHandler::process_events` 从 `0x3d3630` 开始。`0x3d37e5` 归还队列独占借用，`0x3d3841` 仍在同一个函数内写栈上的判别值，`0x3d3846` 检查订阅表。`0x3d372d` 经虚表 `+32` 调用回调，`0x3d3893` 丢弃事件。不能把栈写入位置当作另一个分派函数的入口。原件的借用冲突定位为 `467:42`。

〔观测〕玩家、回放观察和协议记录现共用取出、分派、通知观察者的循环。观察回放时只再借模块容器，事件仍归循环所有。观察者能看到没有订阅者的事件，回调也能继续排队。单步入口留给研究驱动，过滤入口另用于完整仓库的会话测试。`process_events_with` 是复原时共用的泛型助手，原作者的源码写法未知。

〔观测〕以 `b748c3ae` 的 Linux 普通优化库为基线，分开切换共用循环和单步入口的编译条件。只共用循环时仍有独立 `dispatch`，只限制单步入口时它已消失。两处都改后，在本次普通、录像和 rustc 1.96.0 v0 三库，虚调用分别落在 `0x456635`、`0x3ff015`、`0x505fe4`。这三份的整张订阅表为空时另走一个循环，普通库两条路径分别在 `0x45664a` 和 `0x456815` 丢弃事件。只让某种事件没有订阅者覆盖不到第二处。

〔观测〕同一源码只改主 crate 的编译参数，`-C opt-level=2` 和 `-C opt-level=s` 各只剩一处正常丢弃。`-C codegen-units=1` 仍有两处，但名字消息的入队已内联。探针按回调、丢弃参数和借用归还定位事件，按实际入队和清理方式跟踪字符串。〔未知〕不能据此倒推出发行版的完整编译选项。

〔观测〕用 Linux 原件和各库实际执行两个名字管理器回调与观察回调。六例普通和暂存队列、八例注入借用冲突，共 2,504 步记录相符。另建共用此队列、没有订阅的第二个处理器，按 `5、22、14` 投入三条事件，23 步记录相符，含字符串释放。旧版、两项单改、合改及不同优化配置均按各自边界核验。错认两种分派方式、借用位置错配、事件栈槽偏移八字节均被拒绝。记录覆盖分派顺序、所有权和冲突位置，不涵盖每条指令。

复跑 `.reference/venv/bin/python -B re/tools/event_pump_pair.py --check --player LIB`，每个未剥符号的 Linux 玩家库各加一次 `--player`。有独立分派函数的旧库须单跑并传 `--previous-handler` 指向对应提交的 `src/graphwar_event_handler.rs`。另用 `event_handler_oracle.py --check` 检查五份原件的注册与派发。

### 533.2. 每名己方士兵都重新查询对手

〔观测〕Linux 2.0.60 的 26 个布局谓词共测 592 组。内码 5、9、11、14、15、18、19、20 占 245 组。先算路径，再查己方一次，随后按己方人数查对手 977 次，其中路径表为空时仍查了 29 次。22 关完整开局另有 105 个候选，100 次寻路，8 个对战候选查了 29 次对手。两批的 24 个查兵位置共记录 1,259 次访问。

〔观测〕以内码 5 的 `0x4a0db0` 为例，先调用 `0x467530`。按孤立布局、开局分列，`0x4a0e72` 查己方 14、1 次，`0x4a0f5e` 查对手 26、2 次，`0x4a125a` 在路径表为空时查对手 2、0 次。测试现经实际士兵表按归属取兵，去掉了测试用布局中的独立对手切片和替代判定。

〔观测〕另给双方横坐标 −16 和 16，各有纵坐标 ±8 的两名士兵。分别在对手 95、94 的位置放半径 2 的障碍，原件均拒绝，清除后均接受。只挡住 95，经 `0x442330` 将它的归属依次设为 93、800、93，结果为拒绝、接受、拒绝，各轮查兵次序仍为 90、93、93。这七项单测对照不计入上述两批访问量。

复跑 `re/tools/owner_queries.py --check`、`campaign_open_oracle.py --check` 和 `campaign_callbacks.py --check --history`。另以 `target_collectors.py --check --library LIB` 对照含控制组的 13 个靶场关卡。

### 533.3. 两种采样模式中的六处求值

〔观测〕采样器直接传入 `x、y、0.0`，记录实参的包装只在研究单测中编译。逐一跟踪普通模式完整步、半步和微分方程四次求值，Linux 原件六处指令为 `0x3c2990、0x3c2a1c、0x3c262f、0x3c26f0、0x3c2734、0x3c276f`。计算调用目标时包括寄存器间接调用。改动前后均调用递归求值器，未见本次改写改变这六个目标。

〔逐位〕`sampler_calls.py` 对 Linux、Android 两份原件及本次四份 Linux、一份 Android 玩家库，送入相同的 Linux 解析词元。序号 0、2、76、82 共 353 次求值的三参 8,472 字节、24 点的 384 字节相符。这里只在点列扩容边界模拟分配，不能外推其他公式的数学库结果。

〔逐位〕`sampler_oracle.py` 从两份原件重取 90 例，504 点相同，六处调用数依次为 3,070、532、352、2,866、2,866、2,866。步长为正无穷的两例中，实参各有 300 个 NaN 符号不同，两侧指纹分别保留。将 Linux 实参与点列共 309,312 字节交给研究单测，开发和优化配置均一致，翻转首字节一位即失败。

以 `GW2_SAMPLER_BYTES` 指定临时文件，依次执行 `.reference/venv/bin/python re/tools/sampler_oracle.py --check`、`cargo test --locked --offline -p gw2-rebuild --lib _scaffold::sampler` 及其 `--release` 版。正式库另用 `.reference/venv/bin/python re/tools/sampler_calls.py --check --player LIB`，多库重复传参。

### 533.4. 固定关卡键再换后端引用

〔观测〕补查 C-33。保留 §460 七组关卡名，另固定关卡键，只让替身在前两次调用返回前改写根节点保存的 `Rc`。五份原件仍用 A、B、C。`b748c3ae` 与本次 Linux rustc 1.99.1 普通、录像均用 A、A、A，1.96.0 v0 普通用 A、B、B。探针跟随实际调用，允许启动本地客户端的步骤保留独立函数。各库均拒绝两种陈旧键。Linux 各库另拒绝一次错认后端，玩家库还查两次提前返回。

〔未知〕探针在借用仍有效时直接改写根节点里的引用，与经 `RefCell` 改动内层客户端或服务端有别。现有源码只找到初始化时写入，未证实正常选关可以触发这一替换。保留机器码差异，不加易失读取。复跑 `level_key_sites.py --check --negative --player LIB --video VIDEO_LIB` 和 `root_command_scope.py --check --player LIB`，后者另查四种选择和八个转发键。

## 534. 暂停取时、障碍回调和回放列表的读取边界

### 534.1. 暂停先看冻结标记，再从所在分支读钟

〔观测〕Linux 2.0.60 在 `0x3d60d9` 读取冻结标记，分支内各有一次取时 `0x3d60e4`、`0x3d60f0`。恢复时 `0x3d6100` 将两个时刻相减，`0x3d6110` 把差值加回基准。两项查询 `0x51947f`、`0x51955f` 也走时刻减时刻。同步则在 `0x3d6694` 经 `0x9baf40` 调 `0x90c740`，从时刻减去已流逝的时长，基准写完才判断冻结状态。

〔观测〕Windows COFF 的 `0x13413e`、`0x13419f`、`0x13428f` 均去 `Instant::sub(Instant)`，`0x1340e8` 去 `Instant::sub(Duration)`。Linux 的 `0x90cdd0`、`0x90c740`、`0x90c180` 和 rustc 1.96.0 x86_64 GNU 标准库具名的两种减法与 `AddAssign<Duration>` 各有 62、72、79 字节。只将直接调用和 RIP 相对访问的位移清零后字节相同，屏蔽位置也相同。复跑 `replay_clock_operators.py --check --libstd LIBSTD_SO`。

〔观测〕`replay_clock_pair.py --check --previous OLD --player LIB` 走空回放和实际持有的时钟，参数可重复。`4370d2cf` 和本次各测 Linux 1.99.1 普通与录像、1.96.0 v0 普通。各库六例。三次切换含倒退 2 ns，旧库都先读钟，本次与原版都先看标记。重新同步在运行时取时一次，冻结时取时两次，样本相隔 37 ns。旧、新、原版都保留第二个时刻。时钟样本由测试给定，移除了借测试传入时刻的额外切换和同步方法。

〔逐位〕各库 `Duration::MAX` 溢出的 47 字节文本相同。〔观测〕旧库手动解包失败指向调用方。本次按值相减，1.96.0 和原件同指向 `library/std/src/time.rs:445:33`，1.99.1 指向减式的左操作数。独立小程序只做 `now - Duration::MAX`，1.96.0 仍报标准库该行，1.99.1 和 1.101.0 都报调用方。最初把新工具链也限定在标准库行号，已按这组复测修正。新旧库互换均被拒绝。

〔逐位〕`tick_platforms.py --check --history` 在 Linux、Android、Windows 和四版双架构 macOS 共 11 份原件上重取 53 例 × 2 状态 × 2 查询。上述六份新旧库的等待时长、小数 tick 位型及失败文本也与 Linux 一致。`replay_injection_scope.py --check --player LIB --video VIDEO` 的 68 例最终字段和失败类别均相符。另以 `replay_player_oracle.py --check` 重取 401 份回放、103,183 条事件、2,754 个普通与 1,591 个片段检查点，Linux 和 Android 共 5,568 次查询。操作顺序的差异未在这些输入上产生不同的时钟数值。

### 534.2. 障碍订阅每次都借用新复制的句柄

〔观测〕Linux `GraphwarPlane::ready` 的创建、破坏、清空订阅在 `0x4b7cb1`、`0x4b7d67`、`0x4b7e19`。前两者共用 `0x4b8210`，在 `0x4b8241` 复制，`0x4b8276` 可变借用栈上副本。清空在 `0x4b803c`、`0x4b8071` 做同样两步。Android 三个登记点为 `0x4bde70`、`0x4bdf20`、`0x4bdfd0`。

〔观测〕`plane_ready_callbacks.py --check --negative --player LIB --android ARM --previous OLD --previous-android OLD_ARM`。每份库 3 种事件，各以未缓存、已有缓存的捕获值重复调用两次，另各调一次 `FnOnce`。Linux 与 Android 原件在 18 次调用中均查找 9 次，缓存写入栈副本。`4370d2cf` 的上述三份 Linux 和 Android arm64 库都只查 6 次，写入了闭包捕获值。本次四库均恢复 9 次。两平台共 8 个反例均拒绝。引擎类型检查、存储查找等由替身提供。

〔逐位〕逐次核对 72 字节事件、借用归还和局部矩形。三种输入分别得到 `(500,320,540,360)`、`(460,240,500,280)` 和 `(0,0,1000,600)`。在 Linux 上另跑 `plane_upload_scene.py --check --client CLIENT`，Godot 4.7.2、X11、llvmpipe，普通、录像、开发三次对照各读回 11 个阶段，每端 13,200,000 字节相同。覆盖添加、挖洞、离场与重入，未比较其他渲染器。

〔观测〕`gdext_plane_initial.py`、`plane_stack.py` 各带 `--check --player LIB`。三份优化库各过 8 个初始构造例、3 次绘制、3 次双矩形刷新和 1 次空刷新。旧绘制探针伪造的释放成功值与 1.96.0 的 `Result` 布局不合，现只建立一层可变借用，交给各库自己的 `decrement_mut` 归还并检查计数。

〔观测〕Android 玩家库这次在 `ready` 用 `x24` 保存根节点，`w26` 跨调用保留标记。`android_grid.py --check --player ARM` 继续执行实际类别分支，分别对照三个具名 getter 的表偏移，再提供合成纹理。14 例含引用检查的事件序列与原件相同。`android_ready.py --check --negative --player ARM` 的 8 处节点转换保持成功和失败双向检查。名称被折叠时，另核对节点来源、完整名称、错误长度及逐字节改名。仅为离线指令对照。

### 534.3. 回放列表按文件顺序取值，64 KiB 只用于研究预览

〔观测〕Linux `0x4c6f40` 在 `0x4c70f2` 调 `0x3d7950`，向 `FileAccess` 请求最多 10,000,000 字节文件内容。`0x4c70f7` 取得事件向量，`0x4c7553` 所在循环逐条访问。`replay_row_boundary.py --check` 在文件入口给出合成 gzip，表中每行的向量长度和访问次数相等。图标列按坐标、函数、回合、时间顺序列值。

| 明文字节 | gzip 字节 | 事件数 | 列表结果 |
|---:|---:|---:|---|
| 65,536 | 408 | 1,392 | First，1/0/0/2，限时 17 |
| 65,919 | 540 或 65,947 | 1,398 | Last 甲，0/1/1/5，无上限 |
| 66,296 | 603 | 1,404 | 末尾追加 tick 为 0 的六条旧值，回到 First 和原四图标 |
| 65,972 | 546 | 1,399 | 只清空末尾名称，保留模式值但不建行 |

〔观测〕`replay_rows_scene.py --check --late-modes --player --release --client CLIENT` 用 65,947 字节文件与原版同跑，普通、录像及开发库（去掉 `--player --release`）都显示 Last 甲及四个后写图标。常规与追加样本均测点击前原样、换文件两条路径，每条比较 21 次列表快照。普通库常规样本另加 `--check-narrow`，核对 64×64 下 14 次信号、恢复 1600×900 后播放。

〔观测〕`re/scaffold/replay_meta.rs` 解压完整文件后只扫描前 64 KiB，截在多字节字符内时回退，不能用于断言游戏也截断。旧测试缺少 `GW2_REPLAYS_DIR` 时会直接返回，空目录也会空跑。现由研究包选择语料。临时无快照副本验证了缺料时忽略、两种目录变量都能选中合成样本，以及强跑、强制快照、空目录、仅清单、缺目录和损坏 gzip 等七个失败例。

〔观测〕按 [构建说明中的本地语料选择](18-build.md#51-本地语料的选择和失败条件) 强制验收，默认和扩展两套均实读 401 份，剔除两份清单。1,025,984 字节解压为 10,608,266 字节，预览扫描计数合计 9,560,569。390 份有元数据，相关行最远起点 62,401，五个字段都与全扫描相同。时钟另列内嵌 22 组 216 步、冻结 6 组 90 步，均含直接和经后端两种驱动。缺少快照仍可跑内嵌组，冻结组单列跳过。

## 535. 用异常展开范围区分入口与内部片段

### 535.1. 这次改变了哪些起点

〔观测〕以 `a06087f5` 为基线，[复核表](../fixtures/fde_review.tsv) 从 176 增至 208。保留 §430 的历史结果和全部 176 条原记录。以地址联结两版 [Linux 总表](../fixtures/global_triage.tsv)，13,263 个主键相同。恰好 32 个地址的行发生变化，均在新增集内。其中名称、层级和证据各变 32 条，子类 31 条，入口或片段归属 30 条，一级类别 5 条。`implemented` 保持 559。

〔观测〕另从 `readelf -Wwf` 提取 Linux 原件各节合计 13,430 条异常展开记录（FDE）。取包含目标地址的范围，按 `objdump` 从各范围起始处顺序解码。新增 26 个入口、4 个基本块首、2 个指令内部位置。208 条合计 56 个入口、4 个基本块首、148 个指令内部位置，其中 7 个落在多字节 `nop` 中。没有把分母外的父范围加进 13,263。

| 检查工具 | 新增起点 | 对照的边界 |
|---|---:|---|
| `f2_medium.py` | 2 | `0x5c53ab`、`0x5c6507` 各在一条 `mov` 的 +2 字节 |
| `f2_fmt.py` | 7 | 4 个值转换入口，3 个格式化函数内部的块首 |
| `f2_tls.py` | 2 | 线程退出回调和线程局部存储路径中的块首 |
| `f2_state_tables.py` | 12 | 具名类型、析构和共享方法，共用入口保留匿名接收者 |
| `audio_drop_sites.py` | 2 | 函数音频表操作、键值对析构 |
| `f2_drop_names.py` | 5 | 连接池构造、命令构造与递归释放 |
| `f2_high_edges.py` | 2 | 完成状态写入和唤醒 |

〔观测〕从 `0x5c6507` 单独解码可见 `cmp al,0x24`。从 `0x5c64f0` 顺序读，实际被 `0x5c6505` 的四字节 `mov` 覆盖。另四个块首 `0x5e0c95`、`0x780277`、`0x780562`、`0x8a84a0` 分别有 9、1、4、2 个范围内直跳来源。末项与 §430 的 `0x8a84e5` 同处 `0x8a8450..0x8a8552`，后者仍是指令内部。两类都归 `dup:ghidra-split`，分别记录前驱和指令偏移。

### 535.2. 具名对照和名称推断

〔观测〕Linux `0x830430` 内 `0x8326e3` 调 `0x8340b0`，后者在 `0x834398` 自调用。Android、Windows 和两份 macOS 2.0.60 的相应目标具名 `subcommands`。两份 Mac 还保留 `_copy_subtree_for_help` 泛型实参。Linux `__cxa_thread_atexit_impl` 的 `0x4dc6d1` 经 `0x9bc1d8` 调 `0x8dbc80`，后者再调 `0x8cb380` 初始化系统函数槽。

〔推断〕据调用、名字和 Linux 1.96.0 v0 具名库，以上两条旧名分别由 `_propagate` 和 `OnceLock` 包装改作 `Command::subcommands` 及 `godot_ffi::linux_reload_workaround::thread_atexit`。保留 v3 当时的 1,666 条裁决，此批后 1,660 条直接进入主表，6 条有后续更名。`L5-region` 仍有 4,508 条，`L4-prop` 606 条。

〔观测〕五份原件的依赖路径为 `hyper-util 0.1.6`。Linux `0x54e050` 构造时在 `0x54e0c4`、`0x54e126` 取 `0x964ba8`、`0x964bc8` 两张表，两类对象大小和对齐均为 16、8。Mac 两架构具名 `common`。本次具名 Linux 对照为 `0.1.22` 的 `client::legacy`，计时器表在 `reset` 前多了 `now`，故 `reset` 从 +40 变为 +48。〔逐位〕屏蔽外部相对位移且保留重复目标关系后，构造器 880 字节、两表中六个对应方法分别相同。〔推断〕Linux 原件具体类型按原件跨平台证据填写。仅凭构造器归一结果无法区分这两组泛型参数。

〔观测〕`0x443780` 由音频处理 `0x4c0285` 调用，清理分支 `0x443984` 释放值。`0x480790` 释放键值对，涉及游戏自定义析构。核对对象存活、失效、缺席和 PCM 引用是否独占的 12 种组合。这两个入口归入带游戏类型的标准库实例。`0x697380` 和 `0x69bb00` 的复核还显示六条 v3 通道标签与实际发送方向有出入，本批保留这些调用者，单列复查。共享的唤醒入口仅凭本体不能确定具体 crate。

### 535.3. 复跑和证据范围

在仓库根用 `.reference/venv/bin/python` 运行 `re/tools/` 下的脚本。`fde_review.py --check --check-global` 根据原件和冻结证据重算表及主表投影。原始二进制不入库。没有原件时可跑 `test_fde_review.py` 的文本校验，检查登记表、替代关系、块首前驱和偏移错误。这部分不等于重新执行原件。

〔观测〕分别对上表脚本执行 `--check`。`f2_medium.py` 无其他参数。`f2_tls.py` 加 `--player96 LIB`，`f2_fmt.py` 加 `--negative --player96 LIB`，其余四项加 `--negative --player LIB`。这里 `LIB` 用 Linux 1.96.0 v0 未剥离的玩家库。具名对照额外核对调用顺序、表结构或模拟输入，按各脚本输出分列。只生成投影时不计这些额外比较，外部名称也不等于原版 Rust 源码拼写。

## 536. 外观按钮在进入设置方法前复制字符串

### 536.1. 选择、保存与预览

〔观测〕[§363](#363-外观按钮的借用和点击顺序) 的三种按钮都先独占借用玩家配置，再把传入的文本复制成自有串。Linux 2.0.60 选皮肤时，`0x4f7962` 借用，`0x4f79a1` 分配，`0x4f79bb` 复制，`0x4f79e1` 把栈上三字交给配置。Android ARM64 在 `0x44f7d0` 借用，`0x44f808` 分配，`0x44f81c` 复制。表中列的是调用指令及目的地址。

| 按钮 | Linux 调用 → 设置方法 | Android 调用 → 设置方法 | Android 保存调用 → 归还借用的位置 |
|---|---|---|---|
| 皮肤 | `0x4f79e1 → 0x417e20` | `0x44f838 → 0x392be8` | `0x392c44 → 0x44f84c` |
| 脸 | `0x4f7903 → 0x417d50` | `0x44f760 → 0x392b10` | `0x392b6c → 0x44f76c` |
| 帽子 | `0x4f7833 → 0x417c70` | `0x44f68c → 0x392a38` | `0x392a94 → 0x44f698` |

〔观测〕配置锁定时只替换预览值。解锁时另复制一份，先替换保存值，保存入口仍能看到旧预览。两条路径随后都释放旧预览、移入入参并递增计数。`a06087f5` 的按钮在进入设置方法时还传原始切片，复制发生在方法内。本次将三个设置方法的入参收窄为 `String`，在按钮取得借用后构造。〔推断〕编译结果支持该传值方式，原表达式写法未知。

〔逐位〕[Linux](../tools/profile_selection_pair.py) 和 [Android](../tools/android_selection_pair.py) 各自比较原件与新旧库。Linux 每版含 1.99.1 普通和录像、1.96.0 v0 普通，Android 每版一份 ARM64 库。每份 18 例，三类各测商品名、空串和多字节串，分锁定与解锁。逐例核对原文字节、预览和保存值、容量与长度、计数 13→14，另在每次执行内核对输入输出的指针归属。每份九次进入保存替身、九次只预览。分配和引擎接口使用替身，Linux 到归还借用的写入点，Android 再确认借用字已恢复。没有在模拟器内实写档案。

〔观测〕改名另走 `PlayerShowcase::on_text_change`。Linux `0x4efe72` 独占后，`0x4efe80` 经 `0x9bc298` 调 `0x8bc7a0` 转换，`0x4efeb5` 保存。Android `0x448e00` 独占，`0x448e0c` 调 `0x7cd284` 按值转换 `GString`，`0x448e3c` 保存。当时仅由这两处无法确定独立 `set_name` 及其源签名。[§552](#552-改名移交缓冲区点选外观区分预览与保存) 补入 Windows 独立入口和两端的缓冲区归属。

### 536.2. 实际场景与模拟边界

〔观测〕Linux 每种新玩家库各与原件跑一次 [实际回调](../tools/player_profile_order_scene.py) 和 [编辑与图标](../tools/player_profile_scene.py)。每组 15 次操作含 10 次写入、4 次打开失败、1 次只预览。44 个编辑或档案状态和三组各 42 个图标相符。追踪允许具名的按钮方法和 `open_write` 分别保留独立调用。皮肤查表内联时从刷新方法的调用位置筛选，核对表地址、名称和借用状态。

〔观测〕两份 Android 复原库均由 rustc 1.99.1 构建。`android_grid.py` 先核最外层 VBox 查询如何把结果槽传给递归调用。旧库从 `x8` 取槽，新库从 `x0` 取槽后在递归前重新放进 `x8`，节点和名称各顺移一个寄存器。两库各 14 例与原件轨迹相同。`android_profile_pair.py` 另按具名方法区分串与切片，96 个样本中每份有 33 次保存入口、21 次交付文字、12 次写入打开失败。仅为 ARM64 指令模拟，未在设备上执行。

在仓库根用 `.reference/venv/bin/python` 执行 `re/tools/` 下的检查。下列 `OLD` 与 `LIB` 分别为同平台的旧库和新库，`C` 是导入过资源的完整 Linux 工程。场景检查在单 CPU、隔离网络的进程内运行。

```bash
P=.reference/venv/bin/python
"$P" re/tools/profile_selection_pair.py --check --previous "$OLD" --player "$LIB"
"$P" re/tools/player_profile_order_scene.py --check --client "$C"
"$P" re/tools/player_profile_scene.py --check --client "$C"
"$P" re/tools/android_selection_pair.py --check --previous "$OLD_ARM" --player "$ARM"
"$P" re/tools/android_grid.py --check --player "$ARM"
"$P" re/tools/android_profile_pair.py --check --player "$ARM"
```

### 536.3. 研究构建中的回放保存

〔观测〕沿用 [§415](#415-自动保存时的路径和文件生命周期) 的玩家保存顺序。去掉 `replay_store::engine_ready` 跨区调用，无绑定的研究构建清空事件，有绑定的研究构建在引擎未初始化时清空并返回，测试文件接管仍在最前。玩家原先就不执行该检查。`replay_path_pair.py --check --player LIB` 对三份新 Linux 库各复核十个路径和关闭用例以及未绑定入口。正式构建没有新增引擎就绪判断。

## 537. 回放检查点的末项与精确命中

### 537.1. 两张表的最后一次追加

〔观测〕[构造探针](../tools/checkpoint_build.py)在 Linux `0x3d6d70` 和 Android `0x3d9878` 分别跟踪普通表、剪辑表。循环结束后取**文件末项**的 tick，先给普通表，再给剪辑表。Linux `0x3d6edc` 读到 EBX，`0x3d6f02 / 0x3d6f2a` 存入两表。Android `0x3d99b4` 读到 W21，`0x3d99d0 / 0x3d99f8` 存入。末项若也是状态切换，循环内的读取另计。只含一条无关事件时，两表均从空表扩容，中间没有重取末项。

〔逐位〕两份原件与改前、改后各四库，每份运行 21 例，共投影 870 项，每项 80 字节。逐例核对输入事件头移入、两表排序去重结果、容量、空表头 `(0,4,0)`、输出偏移 0 与 88 的初值及未触碰的空隙。各自进入 `grow_one` 115 次、`ipnsort` 14 次。分配器用替身，非空指针按各自分配结果核对，未比较绝对地址。〔观测〕对象各字段最终写回顺序仍有差异。

〔推断〕局部变量能表达一次读取。`7c25a29d` 的 Linux 普通、录像及 Android 库在两次追加中间会重读，Linux Rust 1.96 v0 库本来就只读一次。本次四库都只读一次。不能据此确定原版变量写法，未见玩家结果变化。

### 537.2. 命中与插入点

〔观测〕[前后查找探针](../tools/replay_seek_pair.py)给 `[2,4,9,16,99]` 传入 4 和 5。前进与剪辑均读下标 `2,1,2,1,2`，都选 9。五份原件在末次比较后分流，等值用命中位置加一，未命中用插入点。下表给入口和跳转，Windows 为 RVA。

| 2.0.60 | 前进 | 剪辑 | 后退入口 |
|---|---|---|---|
| Linux | 0x3d68b0 → 0x3d6905 | 0x515140 → 0x515196 | 0x3d6bb0 |
| Android | 0x3d929c → 0x3d930c | 0x40745c → 0x4074c0 | 0x3d9658 |
| Windows | 0x18e5a0 → 0x18e5f7 | 0x12f190 → 0x12f1e7，另有 0x18e8a0 → 0x18e8f7 | 0x18e920 |
| macOS Intel | 0x4fc80 → 0x4fcd5 | 0x30e70 → 0x30ec6 | 0x4ffa0 |
| macOS ARM | 0xf2730 → 0xf27a0 | 0x149398 → 0x1493fc | 0xf2b00 |

〔观测〕每份原件及八份新旧库各跑 432 次前后寻址与 216 次剪辑查询，Windows 独立剪辑入口另跑 144 次。时钟与注入使用替身。四份旧库的 `partition_point` 在区分例中走同一条路径，改用 `binary_search` 后四份都重现等值分流。对调新旧判断的 16 项反例全部拒绝，两份原件也均拒绝构造时重读的预期。〔推断〕去重表上的返回值相同，证据约束比较路径，无法确定原作者选择了哪个标准库方法。

### 537.3. 复跑

`P=.reference/venv/bin/python`。下面以同配置的普通 Linux 新旧库为例。构造探针复跑旧 1.96 v0 时改用 `--player`。省略库时只查原件，玩家项跳过。

```bash
"$P" re/tools/checkpoint_build.py --check --negative --reload "$OLD" --player "$LIB"
"$P" re/tools/replay_seek_pair.py --check --negative --previous "$OLD" --player "$LIB"
"$P" re/tools/replay_player_oracle.py --check
cargo test --offline --locked --test replay_player_truth -- --nocapture
"$P" re/tools/replay_scene.py --check --check-roots --check-life --check-lines --client "$C"
"$P" re/tools/replay_export_scene.py --check --check-sizes --client "$VIDEO_CLIENT"
```

〔观测〕回放原件重跑 14 会话 153 步。冻结 401 份含 103183 条事件，2754 个普通和 1591 个剪辑检查点，Linux 与 Android 共 5568 次查询。Linux 开发、普通、录像三库各对照三段实录，每段 15 个界面状态，另查生命标记和曲线。普通版导出用 `--no-video`，仅生成截图。开发版用 `--trace-debug`，六次按键对照 33 条观测。录像版在 768×464、640×480、960×640 各解码一幅 PNG 与两段 H.264，帧数依次为 4/89、4/90、3/89。未主张编码内容逐位相同。

## 538. 回放验收实际读到了哪些输入

### 538.1. 完整窗口与独立分母

〔观测〕独立解压冻结快照，先按 `guardrails.json` 查文件名与内容，再对照 [§537](#537-回放检查点的末项与精确命中) 的原版逐文件事件数。401 份共 103183 行。按文件顺序从 `CalculatingResults` 读到 `ExecutingResults`，数区间内的 `FunctionPoints`。1089 次请求，1088 个闭合窗口，其中 8 个没有发射。按文件分别有 2 份零事件、113 份有事件无完整窗口、4 份有窗口无发射、282 份有发射。

〔观测〕[内核与预测器](../scaffold/diffconv.rs) 统计 286 个有窗文件，实际比较 1080 批、1290 发。Normal 565 批 740 发，DiffEq 515 批 550 发。两条内部路径的中间结果相符，另逐位核对 349 个挖洞点和 1290 个爆炸点。共用采样与结算代码，这些结果不能替代与真实报文比较的三个驱动。固定五份子集有 1662 行、18 批 32 发，其中 DiffEq 3 批 6 发。固定测试仍另查真实记录的终点和爆炸坐标。

此前第二份变为坏 gzip、空文件或只有未闭合窗口时，剩余四份仍可报 16 批 30 发通过。现在固定样本逐份要求有完整窗口且确有发射。全量检查保留无发射文件，逐项报告。冻结目录经别名传入也按原清单检查。自备目录另列，目录枚举失败、断链、子目录、坏文件和全体无可比发射均报错。[入口](../src/lib.rs)与预览测试共用清单和事件行数检查，行数核对单独使用时不证明文件内容相同。

### 538.2. 缺报文与空断言

〔观测〕在 `7c25a29d` 的隔离归档中，仅处理 `1782640359` 的第 0 批时，在内核 `fire_batch` 返回后分别去掉唯一一条 `FunctionInfo`、截去末尾的 `}`、去掉非空 `corrected_function` 字段。前两项均虚报 32/32，第三项查出 31/32。原因是丢弃无法解析的报文后，缺项直接跳过文本比较。现在逐发检查两端报文、顺序、原文本与修正字段，缺失、重复或解码失败均报出所在文件与批次。三项反例均失败，正常数据仍通过。字段存在且内容为空串是有效情况。

〔观测〕四份公开夹具的测试另核对以下规模。偏移移除 106 次正常返回、3 次 panic。名字的设置、移除和回放各 5 步。录制器在首行订阅布局后有 54 步，包含 5 次写入共 1141 字节和 2 次打开失败。事件覆盖 74 个 tag，每项都须有检查，分别为拒绝 838、原样 333、重编码 209。

在 `b2422644` 的独立副本内，对这四份夹具逐份清空、删末行、只保留首行。再对事件检查做六组变异，分别清空全部、清空一项、三类各少一条、清空一项并由别项补足总数。相同 18 组输入，原目标函数漏检 17 组，计同文件其余测试漏检 14 组。改后各组都被拒绝。变异只测试检查器的检出能力，未改变原夹具及其证据等级。

### 538.3. 复跑

```bash
GW2_PARITY_FULL=1 cargo test --release --locked --offline --test diffconv_parity -- --nocapture
python3 re/tools/replay_parity_inputs.py --check
cargo test --offline --locked --test replay_diff --test function_token_truth --test graphwar_name_manager --test event_layout_truth --test game_recorder_truth
```

[本地输入检查](../tools/replay_parity_inputs.py)要求冻结快照与创建符号链接的能力。实跑三组正例和十二组反例，断言执行的测试名、结果与拒绝原因。探索用 CLI 可以略过无法解码的文件并报告，不能用于宣称已对全量逐份验收。无快照的 Linux 归档另跑公开入口，19 套中 16 套实际执行，124 项通过，10 项忽略。`GW2_REQUIRE_REPLAY_SNAPSHOT=1` 在缺快照时构建失败，`GW2_PARITY_FULL=1` 指定的全量测试缺语料时运行失败。

## 539. 六个通道发送端的析构入口

〔观测〕沿用 [§535](#535-用异常展开范围区分入口与内部片段) 的起点口径。[旧表](../fixtures/v3_task_e_ruststd.tsv) 规则 `R_TOKIO_ONESHOT_DROP` 下六个 `partial` 起点都在各自 FDE 开头。独立用 `readelf -Wwf`、`readelf -Wr` 和 `objdump -d -Mintel` 核对，先确认阳性槽 `0x9bac98 → 0x3c2530`。前两处状态辅助函数 `0x69bb00` 和 `0x697380` 已另行指认，这次核对调用者。

| Linux 2.0.60 入口 | FDE 字节数 | 调用处 | 槽及目标 | 结构线索 |
|---|---:|---|---|---|
| 0x5293d0 / 0x5934c0 / 0x593880 | 各 176 | 0x529403 / 0x5934f3 / 0x5938b3 | 0x9bc4e8 → 0x69bb00 | 两个 Arc，消费唤醒 |
| 0x529e90 | 122 | 0x529eb1 | 0x9bc4c8 → 0x697380 | 一个 Arc，状态 +0xc0 |
| 0x52a200 / 0x52b450 | 各 113 | 0x52a21e / 0x52b46e | 0x9bc4c8 → 0x697380 | 一个 Arc，状态 +0x30 |

〔观测〕第一组在偏移 0x10 的标记为 2 时跳过。偏移 0x40 计数减至零才清 0x38 处最高位。空闲且已有登记时取出 Waker，清槽，经表偏移 8 消费唤醒。后两行要先通过外层标记及内层指针检查，未关闭时置完成位，旧状态 `s & 5 == 1` 才经偏移 16 借用唤醒。覆盖全部 16 种低四位组合可区分登记接收与登记发送的条件。

〔推断〕结合 macOS 具名调用和 Linux 1.96 复编，前三处改为 `futures_channel::mpsc::Sender<T>` 析构，后三处改为 `Option<tokio::sync::oneshot::Sender<T>>` 析构。具体 `T` 未知。六处仍为 `na:other`。历史裁决保持 1666 条，现行 [复核表](../fixtures/fde_review.tsv) 的 214 条含 12 条覆盖旧名，主表直接采用的 v3 记录 1654 条。Linux 起点 13263、指认为实现的 559 均不变。

```bash
P=.reference/venv/bin/python
"$P" re/tools/f2_high_edges.py --check --negative --player "$LIB96"
"$P" re/tools/fde_review.py --check --check-global
"$P" re/tools/check_evidence_ledgers.py --check --check-docs
```

〔观测〕`LIB96` 使用 Linux 1.96 v0 玩家库。Linux 原件 72 个析构用例，macOS 两架构各 150 个，复编库 48 个。15 项错误预期均被拒绝，包含原有相邻函数与对象表检查。唤醒目标由探针替代，结果限于选用的槽和调用参数。

## 540. 回放相邻时间戳与发射历史

### 540.1. 同一窗口内的两套时钟

〔观测〕[相邻事件探针](../tools/replay_reversal.py)先核对 401 份冻结回放。103,183 个事件中有 7 份回放共 8 对相邻 tick 下降。记文件内的前一刻为 H，后一刻为 L。5 对为两条 `FunctionInfo`，1 对在进入等待状态后收到 `FunctionInfo`。这 6 对处理首条后均在等待函数。另外两对在设置阶段，分别为士兵信息 13234 → 13215、特效与名字 481 → 480。

〔观测〕Linux 普通帧在 `0x3d7440..0x3d745d` 比较和推进游标，区间注入在 `0x3d62ac..0x3d62e0`，均进入 `0x3e8a60` 复制。Android 对应 `0x3d9f8c..0x3d9fa4`、`0x3d8e84..0x3d8e9c` 和 `0x3ee82c`。合成窗口保留两条的时刻、类别、状态和归属关系，替换文字和编号，在前面加一条已读事件，末尾加 H+1 的停止标记。

| 调用 | 〔观测〕按文件次序的处理 |
|---|---|
| 普通帧 H−1，或从 H−1 注入至 H | 只看首条，未越过 H 提前派发 L。 |
| 普通帧 H | 先 H 后 L，看到标记即停。播放器停在 H，未在两次派发间处理队列。 |
| 从 H−1 注入至 H+1 | 每次派发后处理队列。播放器依次写 H、L、H+1。等待时客户端时钟留在 H，再追 1 拍。设置时客户端时钟退到 L，再分别追 20 拍和 2 拍。 |

〔观测〕状态检查、直接赋时、播放器回写在 Linux `0x3d6395 / 0x3d63ad / 0x3d6284`，Android `0x3d8f2c / 0x3d8f40 / 0x3d8e6c`。两份原件与四份玩家库各 32 组，游标、两套时钟和操作次序均相同，每库比较 280 个观察点。每库两项反例交换首个窗口的两条记录，都被拒绝。

〔观测〕Linux 用真实 22 模块和队列，时间受控。ARM 运行真实复制、推进与入队，模块查询、时间、下游派发及队列消费有替身。〔未知〕未逐帧重放完整文件，未裁定时间戳倒退的成因。

### 540.2. 发射、历史追加和结算的个数

〔观测〕[历史记录探针](../tools/history_recording_pair.py)在全部 401 份文件中数得 1,302 条 `FunctionFire`、29,091 条 `FunctionInfo`。后者的 `corrected_function` 有值 1,291 次，分布于 283 份文件，含 2 个空串。11 份各多一次发射通知。完整结算窗口里只有 1,290 发。文件计数与下述七份派发实验分开。

〔观测〕每份映像在每例建新客户端，经自身解码、远端处理和事件泵，查 69 个订阅中标签 35 的唯一回调。Linux `0x517690 → 0x5041b0 → 0x3e2830 → 0x3d3630`，回调 `0x3f1080`，在 `0x3f0fc2` 发布长度。Android `0x409c70 → 0x4691a4 → 0x3e6df0 → 0x486970`，回调 `0x49d970`，在 `0x49d8b8` 发布长度。

〔逐位〕两原件和四库各按文件顺序派发 89 条士兵、39 条移除、101 条状态、21 条发射和 293 条函数消息，共 543 条。293 次回调的文本、修正值和编号均匹配。追加的 20 行按 UTF-8 字节、玩家与士兵编号核对，7 行使用了与输入不同的文本。每一步还在同一映像内核对已发布行的原始前缀，每行 32 字节。已有记录后收到的 137 条未修正输入均未改写它。

- 〔观测〕`1782714918` 第 151 行发射后文件即止，历史为空。`1782762445` 第 222 行发射，第 224 行追加，文件在第 226 行同步阶段结束，未等到完整结算。
- 〔观测〕`1782764906` 两个空串照录，`1793031021` 四次相同记录全留。`1782642102` 移除所属玩家后保留先前记录。`1784121825` 收到断开状态后仍保留记录。`1782642131` 没有修正文本，未追加。

〔观测〕每库七项错误预期均拒绝。只派发上述五类事件，未推进整局时钟。〔未知〕新建客户端、重连后的显示与面板过滤不由该实验裁决。两个探针未见需要更改回放播放器和历史追加逻辑的差异。

## 541. 本机玩家登记与队伍朝向

### 541.1. 哪个连接可以登记玩家

〔观测〕[登记探针](../tools/local_player_registration.py)在 Linux `0x519f40` 和 Android `0x4115d0` 跟到正常返回或查询电脑玩家模块。先读事件标签，接着检查本机 `Option<u32>`，仅在有连接时读取两个连接号。两号相等才读取玩家编号。

| 原件 | 连接标签，与 1 比较 | 事件连接号 | 本机连接号 | 玩家编号 |
|---|---|---|---|---|
| Linux | 0x519f68 | 0x519f6e | 0x519f71 | 0x519f77 |
| Android | 0x411604 / 0x41160c | 0x411614 | 0x411618 | 0x41162c |

〔观测〕`b2422644` 的 Linux 普通、录像和 Rust 1.96 v0 库先看一个字节，再先取本机连接号。把 `record_player` 的追加放进正向相等分支后，三库都改为四字节与 1 比较，先取事件连接号。Android 旧库看第 0 位，新库对完整 32 位判零。原版 `cmp #1` 接 `b.ne` 与新库 `cbz` 仍能区分，探针只允许玩家库使用后者。〔推断〕合法标签只有 0 和 1，不能用非法枚举推导行为或唯一反推源码。

〔逐位〕每份原件和新旧各四库分别执行 48 例，含无连接、过期连接、0、71、最大编号及重复登记。12 例追加，6 例进入电脑查询。预留八个元素，核对向量头、元素、写入次序和出口。〔观测〕另用 [§454 的队列探针](../tools/local_profile_queue.py)复查 Linux 原件和三份新库，每库 16 批、22 次登记回调、10 次电脑查询。未见连接行为差异。

### 541.2. 判定队伍与当前行动者

〔观测〕[队伍总览探针](../tools/draw_overview_ids.py)跟踪 22 模块客户端的查询、编号加载与共享借用数。Linux `0x4be6e0` 在 `0x4be98f` 读取本机玩家编号，队伍表借用数为 1。`0x4be997` 查询后结束借用，在 `0x4be9a2` 重读编号查当前行动者。`0x4bea75` 查电脑玩家仍用首读。Android `0x4c3b38` 对应 `0x4c3d4c / 0x4c3d58 / 0x4c3d74 / 0x4c3e14`。

〔观测〕四份旧库在借用队伍表前就取值，三个用途共用一次读取。改为保留元素引用，借到队伍表后复制编号，仅行动者查询用原引用。四份新库都在借用数 1 和 0 时各读一次。〔逐位〕两原件和八份新旧库各 170 组正常输入、191 个本机编号，四个标志字节逐项一致。覆盖空队伍、重复编号、机控和行动者列表的长度边界。

〔观测〕只在模拟器客体内把首读后的 7 换成 8。行动者分别为 [7] 和 [8] 时，原件及新库返回 `0x1` 和 `0x10001`，旧库正好相反。电脑查询始终用 7。此操作违反正常共享借用前提，仅辨认值来源，未证明实战可改写或有朝向故障。

## 542. 网格的两种步长与画线位置

〔观测〕[绘制入口探针](../tools/axis_grid_sites.py)记录画线调用的**返回地址**。1702 × 914、每格显示下，先画细竖线和细横线，再画间隔五格的粗线，最后画两条坐标轴。每组粗线的起始边界单独出现。

| 2.0.60 | 绘制入口 | 依次出现的画线返回地址，十六进制 |
|---|---|---|
| Linux | 0x4e05b0 | 4e0777 4e0817 4e08a5 4e094a 4e09cc 4e0a7a 4e0b08 4e0b68 |
| Android | 0x43b400 | 43b58c 43b614 43b69c 43b738 43b7a4 43b840 43b8b8 43b910 |

〔观测〕两原件八处次数均为 `51,31,1,10,1,6,1,1`。四份旧库从一个独立闭包位置调用 102 次。`axis_drawer.rs` 现用闭区间、粗线 `step_by(5)` 和画布分派闭包内联提示。四份新库都从绘制函数直接提交。Linux Rust 1.96.0 v0 的八处次数和顺序重现。1.99.1 普通、录像和 Android 都将粗线展开，22 处依次为 51、31 和 20 次各一条。〔推断〕编译器版本和内联选择都会影响调用位置。不能断定原作者使用了该提示或具体迭代器。

〔逐位〕每库八组图元及参数对齐，按次检查借用、类型检查、绘制、释放，Godot API 用替身。另用 [Linux 构造与绘制探针](../tools/axis_drawer_live.py)重跑普通与录像库，核对创建和重建，覆盖 13 个尺寸 × 4 个模式共 1,612 条线，并在 1702 × 914 枚举所有 256 个模式字节。

〔观测〕[实际场景](../tools/axis_assignment_scene.py)在隔离网络的 X11 虚拟显示中分别比较原版与 Linux 普通、录像两库。每对各开三种场景，首次可见绘制前均已赋值。只显示主轴的回放用模式 1，画 2 条线。每格回放和战役开局用模式 3，画 102 条线。此处记录调用和顺序，未按像素比较抗锯齿。

### 542.1. 复跑 §540 至 §542

在根目录设置 `L V R96LIB A` 为新库路径，依次为 Linux 普通、录像、Rust 1.96.0 v0 普通和 Android arm64，`OL OV OR96 OA` 为 `b2422644` 同配置未剥离旧库。`CLIENT` 和 `VIDEO_CLIENT` 是已导入对应新库的两份本地工程。需要原件、冻结快照和本机依赖。

```bash
P=.reference/venv/bin/python
new=(--player "$L" --player "$V" --player "$R96LIB" --player "$A")
old=(--previous "$OL" --previous "$OV" --previous "$OR96" --previous "$OA")
for t in replay_reversal history_recording_pair; do
  "$P" "re/tools/$t.py" --check --negative "${new[@]}"
done
for t in local_player_registration draw_overview_ids; do
  "$P" "re/tools/$t.py" --check --negative "${old[@]}" "${new[@]}"
done
"$P" re/tools/axis_grid_sites.py --check --negative "${old[@]}" --player "$L" --player "$V" --range "$R96LIB" --player "$A"
"$P" re/tools/local_profile_queue.py --check --negative --player "$L" --player "$V" --player "$R96LIB"
for dir in "$CLIENT" "$VIDEO_CLIENT"; do
  "$P" re/tools/axis_drawer_live.py --check --player "$dir/libgw2_rebuild.so"
  "$P" re/tools/axis_assignment_scene.py --check --expect-aligned --xvfb --client "$dir"
done
```

〔观测〕本批五个新探针与 §537 两个探针共用 [ELF 输入检查](../tools/player_machine.py)。七个工具各自拒绝同一份映像的异名副本、两份原件冒充玩家库及关闭断言的 Python，共 28 项。未传新库时明确输出跳过，不能计作玩家库通过。

## 543. Windows 数学函数的取参和错误码

### 543.1. 先确定操作数位置

〔观测〕[路径探针](../tools/windows_math_routes.py)在每份 x64 GNU DLL 内分别执行递归求值和独立算子。先测五个标签，让 XMM1 至 XMM3 为 9、3、4，栈上第五、第六参数为 1、2。保留全部参数时五项得 `9,3,4,3,−1`，缩参时得 `0,0,0,12,6`。据此只在生效位置放操作数，另一组保留不同值。递归调用次数另以 [§514 的分派探针](../tools/token_dispatch.py)核对。

〔观测〕若把两处都填成同样的数，取错位置也能算出同样的值。以 `pow(1.5,1.25)` 为例，另一位置放 1.125。模拟交换指数来源，原件在进入 `pow` 时拒绝错误参数。内联适配没有这一入口，需比较同库独立算子和递归入口的返回位型才能发现这项差异。这里只模拟取参错误，未见未修改的库取错指数。

### 543.2. 共同返回值以外的状态

〔观测〕原件 `0x2cab0 / 0x2cbd0` 都通向本地 `sin / cos / log / exp / pow`。`tan / log10` 经 `0x1374bd0 / 0x1374b78` 跳到 MSVCRT 导入槽 `0x19c21b0 / 0x19c2128`。异常路径经 `0x137c768 → 0x19c2038` 获取本线程 `_errno` 地址。写入后调用 `0x137ba30`，检查 `__mingw_raise_matherr` 的类别、函数名、两个入参与结果。下表为观测到的三个样本，地址均为 RVA。

| 输入 | 返回 f64 位型 | errno | matherr 类别 |
|---|---|---|---|
| `ln(0)` | `fff0000000000000` | 34 | 3 |
| `pow(−1.5,1.25)` | `fff8000000000000` | 33 | 1 |
| `exp(720)` | `7ff0000000000000` | 34 | 3 |

〔观测〕路径探针从 DLL 实际入口执行，记录本地运算、x87 指令、幂的整数和平方根分支、导入目标、异常实参。动态加载、取地址、`trunc` 和 `_errno` 用替身。`tan` 与 `log10` 观察到达目标时的参数即止。不能据此认定原生数值或实际加载版本。

〔观测〕便携普通调用走上述五项本地和两项直接导入。原样适配会在需要时动态查询 MSVCRT，已解析的指针可复用。另有本地适配配合直接导入、适配配合 UCRT `trunc` 以及七项均用 UCRT 的对照。三项异常在本地适配中保留原错误码，未进入上述报告调用。

〔观测〕[Windows 进程内检查](../tools/windows_player_math.py)在全表之后另测这三项和三个正常输入。每档控制字、每个输入用两个初值，先以 0 按原件、玩家的次序调用，再以 `0x4531` 交换先后。每次独立设置并立即读取 MSVCRT 的实际线程单元，随后恢复原值。每份库共 24 对。只调用递归入口一次，独立算子和错误回调的路径由前述模拟实验另验。

### 543.3. 对照与反例

〔观测〕原件和 13 份不同摘要的玩家 DLL 各执行 15 个输入的两个入口。普通与 `python -O` 结果相同。负例各拒绝 8 次目标或实参篡改和 7 次错误配置。把玩家映像重复提供、改名重复提供或混入原件均不能增加样本数。仅原件时报告未提供玩家，缺对照组的检查单列跳过。下列变量分别指向五类本地映像，同一参数可重复。

```bash
.reference/venv/bin/python re/tools/windows_math_routes.py --check --negative \
  --portable "$F64" --adapter "$ADAPTER" --dual "$DUAL" \
  --adapter-ucrt "$ADAPTER_UCRT" --ucrt "$UCRT"
```

## 544. Windows 便携构建省去数学适配的对照

### 544.1. 独立导出与编译

〔观测〕以 `8c11ce76` 导出无 `re/` 的两份源码。按 Git 对象独立核对 479 个文件和 45 个链接，打包时按 Windows 普通检出把链接存为目标文本。再次对照归档，两份各 524 项。[对照脚本](../tools/windows_math_trial.py)仅在 `f64` 副本将 `lib.rs` 的数学模块引用改为 `std::primitive::f64`，并将 `math_function.rs` 的 `pow` 改为 `powf`。两份工程均保留所有兼容层源码。

〔观测〕在离线 Windows 11 x64（10.0.26300）各用空目标目录跑 §528 的便携构建和合成素材启动。两次均得到 `GW2_CLIENT_READY`。两套 `x86_64-pc-windows-gnu` 工具链均为 Rust 1.99.0（`b940084d7`），按 §527 核对 198 个文件，其中 `self-contained` 49 个。编译前记录源码与锁文件，编译后检查不变。独立比对 Cargo、rustc 两份 DLL 规则和部署后的 DLL。下表为实际引用的项目 Rust 文件数。普通构建不含录像写入模块，`f64` 的唯一兼容文件是 `bot_workers.rs`。

| 变体 | DLL SHA-256 | src / compat / re | 独立算子三组次数 | 两档返回值差数 | errno 差数 |
| --- | --- | --- | --- | --- | --- |
| 原样适配 | `f4e66a208456da6e1f9bab654c4e66ffb0fca5c748834ea4f0b7a3b4994db10d` | 82 / 3 / 0 | 5、3、4 | 0 / 0 | 12 / 24 |
| 直接 f64 | `f244e0c39ac111ad96646eb09b38e6a6003c5caa6f12caa1e3422fe6408d8081` | 82 / 1 / 0 | 0、0、4 | 0 / 0 | 0 / 24 |

〔逐位〕在这台机器上，每档 `027f / 037f` 分别比较同进程原件和玩家的 30,106 个返回值。原件对历史表在 `027f` 仍有一个 `ln` 不同，`037f` 的 `sin / cos / exp / ln / pow` 各有 1,216 / 1,216 / 472 / 1 / 1,948 个不同。另测 §527 的七项 UCRT 负对照，与同机原件相差 7,633 / 5,243 个。保留 C-12。

〔观测〕两份 DLL 带回 Wine 重测，同进程差数与表中相同，UCRT 负对照相差 7,550 / 5,156 个。错置两种错误码预期均在 `ln(0)` 被拒。两档错误码比较的分母是 §543.2 的 24 对，12 个差异均在三类异常。未测游戏其他代码是否消费错误码。

### 544.2. 求值代码与边界

〔逐位〕按 §529 核对 `f64` 的 `0x156ac0 / 0x156be0`。两段指令各扣除 14 处已解析的 32 位位移，余下字节及各 18 项分派表内的相对落点与原件相同（函数长 288 和 683 字节）。〔观测〕两段各七条数学尾跳，递归三处自调，错误分支共用 `0x1681b0` 的词元格式化入口。原样适配缺同名 `pow` 目标，按此判据未通过。

〔观测〕[指令检查](../tools/eval_shape.py)同时识别玩家的旧式与 v0 符号。原件报错位置为 `src/math_function.rs:184:24`，本机构建为 `src\math_function.rs:258:24`。仅给后者显式指定 `--windows-paths`，交换分隔符预期时两边均拒绝。另对 v0 映像模拟 17 个错误，包括同名入口重复、错误类型、调换分派表项与改写未掩码常量，全部拒绝。

〔未知〕以上只证明该无录像副本与所测工具链的组合。调用点吻合不能证明原件的源文件写法或完整链接参数。没有把其余 Windows 工具链改为普通调用，C-36 保持开放。

### 544.3. 复跑次序

在完整研究仓库用 `prepare` 生成两份 ZIP。Windows 各自解到空目录，只预放 §528 的离线下载缓存和依赖源。将检查器和 `build_support/player_checks.py` 放在两个工程以外的同一目录。分别令 `$Mode` 为 `adapter` 或 `f64`，`$Tree` 为对应工程绝对路径，`$Stamp` 为各自工程外的新文件绝对路径。各步要求正常退出。`cargo` 只查第一份规则，完整验收用 `both`。

```bash
python3 re/tools/windows_math_trial.py prepare "$(git rev-parse 8c11ce76)" "$NEW_DIR"
```

```powershell
python -BI $Checker before $Mode $Tree $Stamp
Set-Location $Tree
.\build.cmd --portable --offline --build-only --fill-missing --fallback-font $Font
python -BI $Checker both $Mode $Tree $Stamp
```

回到含本地物证的研究目录，按 §527 准备 x87 适配器和测值输入。对照命令如下。

```powershell
python -BI re\tools\windows_player_math.py --check --x87 x87_control.dll --player $Adapter --expect-abi vec --errno unchanged
python -BI re\tools\windows_player_math.py --check --x87 x87_control.dll --player $F64 --expect-abi vec --errno match
```

```bash
.reference/venv/bin/python re/tools/token_dispatch.py --check --full "$ADAPTER" --player "$F64"
.reference/venv/bin/python re/tools/eval_shape.py --check --windows-paths --player "$F64"
```

## 545. 双端对局记录的跨方向顺序

〔观测〕§151 的[本机记录器](../tools/dual_end_physics_wire.py)复跑时出现一次 `NewConnection` 先于 `NewConnectionRequest`。旧记录器在 `sendall` 返回后才排号。用[同步回包反例](../tools/test_dual_end_physics_room.py)在请求最后一段发出后、发送调用返回前记录两条响应，旧实现稳定先公布响应。不能据旧日志的跨方向序号反推引擎先后。

记录器现按读到数据块后取得锁的顺序登记，转发原始字节，完整发送和解析后按登记顺序公布。执行网络收发时不持有记录锁。跨段的帧按末段登记。发送失败不计为完整交付，解析失败唤醒等待者并报告错误。两向相互独立的消息没有据此建立真实的发送时间顺序。

〔观测〕本地回环请求与响应连续 110 轮通过。另在只启用回环网络的隔离环境中使用 `8c11ce76` 的 Linux 玩家库。普通和录像两种构建各与 Linux 2.0.60 交换一次房主。下表每格为帧数与字节数，C 是加入者，S 是房主。四局均有两次发射、一次死亡，双方检查相符并进入 `EndingGame`。每局一个连接，未修改或注入字节，无解析错误。各局地形和输入不同，只比较同一局的两端。

| 玩家库 SHA-256 前缀 | 房主 | C → S | S → C |
| --- | --- | --- | --- |
| 普通 `ebe31a95aa9bd4ae` | 原版 | 23 / 955 | 151 / 9,409 |
| 普通 `ebe31a95aa9bd4ae` | 复原端 | 24 / 977 | 152 / 9,495 |
| 录像 `504e497c7088c2e2` | 原版 | 23 / 957 | 151 / 9,435 |
| 录像 `504e497c7088c2e2` | 复原端 | 23 / 943 | 149 / 9,184 |

〔观测〕开发库因 8 个研究导出被入口拒绝，未开局。复跑前准备已导入的两份玩家工程和本地参考件，在上述网络环境执行。

```bash
P=.reference/venv/bin/python
"$P" re/tools/test_dual_end_physics_room.py -v
"$P" re/tools/dual_end_physics_room.py --client "$PLAYER_DIR"
"$P" re/tools/dual_end_physics_room.py --client "$VIDEO_DIR"
```

## 546. 回放记录与裸事件的清理入口

### 546.1. 两种记录与两个调用位置

〔观测〕回放的 `EventInfo` 同时携带事件和 tick。Linux 2.0.60 的 `load_game` 在 `0x3d8229` 调用 `0x37bc10`，后者在 `0x37bc50` 调用结构访问器 `0x396de0`。若输入有误，`0x3d823b` 调外层清理。访问器内的序列和映射收尾各有一条异常清理路径，共用内层入口。

| 2.0.60 映像 | 结构访问器 | 内层清理 | 外层清理 |
| --- | --- | --- | --- |
| Linux x86-64 | `0x396de0` | `0x37cff0` | `0x3e62a0` |
| Android arm64 | `0x34f688` | `0x34aea0` | `0x3ea8c0` |
| Windows x64，RVA | `0x1c5c0` | `0x2ba0` | `0x1a2230` |
| macOS x86-64 | `0x1e560` | `0xe70` | `0x8a380` |
| macOS arm64 | `0x1d0c8` | `0xe84` | `0xb3960` |

〔观测〕四份带符号的映像都能分辨 `Result<EventInfo, serde_json::Error>` 的内外两处实例。Android `0x3500b8 / 0x3500c8` 调内层，`0x3da684` 调外层。Windows 另有 `GraphwarEvent::deserialize` 在 `0x1a7a9a / 0x1a7b0a` 调用只含裸事件的结果清理 `0x1aedb0`。〔逐位〕该函数与回放外层的 `0x1a2230` 都长 142 字节。核对四处调用与两处跳转的目标后，去掉六个相对位移字段，余下字节完全相同。只用这个比对条件无法区分类型。

〔推断〕结合调用者、上述具名实例及 Linux 1.96.0 的对照，Linux 内外两处均清理回放解析结果。外层 `0x3e62e6` 尾跳到 `0x3e6830` 释放其中的事件。更正[管理器与容器析构表](../fixtures/audit194_g2_mgrdrop.tsv)第 049 项的调用者名称，保留被调方法的事件类型。内层错误分支 `0x37d00a` 调 `0x37d0f0`，后者推断为 `ErrorCode` 析构。包住它的 `ErrorImpl` 由调用者另外释放 40 字节，不能按这次释放的大小给前一个函数定名。

### 546.2. 普通坏行与异常展开

〔观测〕[Linux 读取实验](../tools/replay_result_drop.py)用 74 种[事件](../fixtures/event_layout_truth.jsonl)各构造序列和映射两行，再加入四条坏行供原件读入。152 次解析保留 148 项，核对了顺序、首字和 tick。四次外层错误清理，内层零次。文件和引擎边界由替身提供。

〔观测〕依据异常表，将 `0x3972d3 / 0x3973df` 的执行分别转入 `0x397981 / 0x397972`，随后从 `0x397989 / 0x39797a` 调内层。成功与错误各两次，释放的（大小，字节对齐）依次是 `(3,1), (4,1)` 和 `(52,1), (40,8)`，随后进入展开恢复入口。只在模拟器中改道。二次异常目标 `0x397996` 仅核对表项。

〔逐位〕Linux Rust 1.96.0 v0 玩家库中，具名解析方法、访问器、内层结果、错误码和事件析构分别长 352、3,004、99、209 和 213 字节。把每段里的外部位移替换为按首次出现编号的目标后，指令、清理区间、事件表 69 个相对偏移与原件相同。148 例和四次改道的释放参数序列也相同。〔观测〕另在 Linux、Android 和两种 Mac 架构上各给选中的清理入口构造 74 个标签和 3 个错误载荷，检查释放参数。错误标签在两份 Mac 上是 64 位全一，Linux 和 Android 为 `0x800000000000004a`。

〔观测〕[Windows 离线实验](../tools/windows_replay_result_drop.py)执行 `0x18fc00` 到 `0x18fb28` 的单行读取片段，148 次追加并逐字节核对 80 字节复制，4 条坏行均保持原数组。按 `.xdata` 内的异常表强制进入四次访问器清理，释放顺序同 Linux。另对裸事件运行 74 次成功、2 次普通错误和 2 次日志路径强制展开。三个替换清理目标的反例均被拒。这里没有运行 Windows 解压、系统异常处理或 Godot。

### 546.3. 分母与复跑

〔观测〕Linux 的 `0x37cff0` 在历史 F2 高风险预分类中，`0x3e62a0` 在 C4 中，均在 13,263 个起点之外。保留历史 F2 的 358 条裁决和 874 条预分类。[现行表](../fixtures/fde_review.tsv)只给分母内的 `0x37bc10 / 0x396de0 / 0x37d0f0` 增补依据，复核表共 217 行。全局分类数量不变，仍有 559 个 `implemented`。这次没有据此新增手写游戏函数。

使用 §539 同配置的 Linux 1.96.0 v0 库。第一个命令另含有断言的原件读档检查，不带 `-O`。省略 `--player96` 时只核原件，另报跳过。第二个命令另需本地 Windows DLL。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/replay_result_drop.py --check --negative --player96 "$PLAYER96"
"$P" -B re/tools/windows_replay_result_drop.py --check --negative
"$P" -B re/tools/audit194_g2_mgrdrop.py --check
"$P" -BO re/tools/v2_task_c48_offdenom.py --check
"$P" -B re/tools/fde_review.py --check --check-global
```

## 547. 从取整估计到实际派发的时点

### 547.1. 时间戳和答复正文的两份证据

〔观测〕[时间戳表](../fixtures/ticks.tsv)有 113 组毫秒偏移和 tick。以首项 5 加上最近的名义 60 Hz 整拍，110 组相同。117、919、974 ms 依次多算 7、1、1 拍。这里没有 113 份报文字节。〔未知〕每个时间戳相对房间读数的偏移。

〔逐位〕[独立抓包](../fixtures/protocol_match.jsonl)中三条 `TickReply` 正文的值为 6、61、124。`reply_source.py --check --player LIB` 先在服务端完成连接和握手。依次把三个值写入房间时钟，每轮送两条请求。Linux 原版 `0x3dee8e` 每次只读一次时钟 `+64` 的四字节计数，再到 `0x3d89e0`。原件和本次三份 Linux 玩家库各返回 68、70、72 字节，六段正文逐字节相同。每帧两字节大端长度由探针补出，另核对发出值。这个实验固定了计数，并未用抓包时刻推算。

〔观测〕`server::tick_at` 只为离线用例估算。研究构建保留 `graphwar_tick_handler::tick_at` 的原调用路径。离线的 `nanos_between` 和 `add_nanos` 同样由研究层提供。三个入口不再编入独立玩家库。

### 547.2. 相邻的通知与开火

〔观测〕`replay_packet_clock.py --check --player LIB` 先核对冻结清单。401 份文件 103,183 条事件，没有 `TickRequest` 和 `TickReply`。同文件相邻且下一条晚一拍的 681 对里，仅 `1793884702` 第 739、740 行依次是 `FunctionInfo`、`FunctionFire`。文件中的事件时标从 13,116 到 13,117。

〔观测〕分别在 Linux 原件、1.99.1 普通与录像、1.96.0 v0 普通库中解码该文件 903 条记录的事件正文，探针读入每行外层 tick。固定时钟、随机源和玩家档案，走回放启动与暂停切换。Linux 后端 `0x515dc0` 先入 `0x3d7380`，再调客户端 `0x518400`，查询和推进分别落在 `0x519450`、`0x519840`。从 10,808 追赶 2,308 拍后，按下表顺序执行八帧。偏移从 13,116 的精确边界起算，行号从 1 起算。

| 偏移（ns） | 帧末客户端 tick | 帧末回放 tick | 已投到第几行 | 主队列长度 |
|---|---:|---:|---:|---:|
| 1、8,000,000、9,000,000、16,000,000、16,666,666 | 13,116 | 13,116 | 739 | 47 |
| 16,666,667 | 13,117 | 13,116 | 739 | 0 |
| 16,666,667（再调用一帧）及 17,000,000 | 13,117 | 13,117 | 740 | 1 |

〔观测〕9 ms 时离线估算已经进了一拍。真实客户端到边界仍未推进，多一纳秒才推进。下一帧即使没有新增时间也会投递开火。四份映像均核对八帧的调用次序、时钟、游标、队列及事件，每份拒绝四组故意改错的预期。只执行到第 740 行，未测实时播放速度。

### 547.3. 暂停时长的宽度

〔逐位〕在 §534 的六例上增加四例。`replay_clock_pair.py --check --previous OLD --player LIB` 以 `4370d2cf` 和当前各三份同配置 Linux 库对照原件。恢复时跨秒相减、反向相减和基准跨秒相加均核对秒及纳秒。暂停 2⁶⁴ ns 时基准推进 18,446,744,073 秒又 709,551,616 ns，超过离线 `u64` 计数的饱和值。这个长暂停只在 Linux 脚本时钟中验证。另跑 `tick_platforms.py --check --history`，11 份原件的两个查询各覆盖 53 组输入、两种状态。

## 548. 诊断记录的作用范围

〔观测〕Linux 打开回放 `0x514f20` 时已有投递。用 `replay_player_oracle.py` 重取 14 组真值，153 步共 1,317 次投递，387 次发生在打开时。探针在 `0x3e2830` 入口分别读播放器游标、事件标签、客户端时钟和播放器 tick。研究构建在首跳前安装观察者，仍在写游标后、注入事件前记录。

〔观测〕测试中曾把同线程的投递混入一个列表。两个客户端分别打开两条、三条合成事件，只回退第一个，现可各自取走自己的记录。单独订阅、不采样时钟的观察者还可以在收到首条后取消订阅。两例见 `re/scaffold/replay/player_truth.rs`。这两项用来约束研究探针。

〔观测〕独立绘图测试过去为创建位图构造临时事件处理器，订阅后立即丢弃。九步测试计入五次额外取号。改用不注册订阅的独立障碍表后计数为零，九份位图合计 5,400,000 字节逐字节相同。作为对照，正式构造器在两次试验中均取一个订阅号。该样本不能解释玩家对局中的历史起始编号。

## 549. 回合判定读到哪一个编号

〔观测〕Linux `0x462b50` 与 Android `0x499fe4` 先取当前士兵列表，查不到才取玩家列表。Linux 在 `0x462b85 / 0x462bd5`、Android 在 `0x49a01c / 0x49a064` 逐个比较 32 位编号。两个列表都在首次命中时停止。探针单独监视成员检查的访存，不把构造列表的读取计入。

〔观测〕`turn_membership.py --check --player NEW... --previous OLD...` 在两份原件、`8c11ce76` 及本次各五份库上执行实际查询、锁和两个列表方法。复原库取 Linux 1.99.1 普通与录像、1.96.0 普通与 v0、Android arm64 普通。使用合成表，人数 0、1、8、15、16、17、26，另加 17 人中 9 人无士兵。每组测顺序和同时模式。每份各 236 次，列表和判定结果相同。

| 每份映像 | 读过的编号总数 | 命中后多读的查询数 | 16 项中首项命中时读几项 |
|---|---:|---:|---:|
| Linux 与 Android 原件 | 3,857 | 0 | 1 |
| 改前的五份库 | 4,697 | 105 | 16 |
| 逐项遍历后的五份库 | 3,857 | 0 | 1 |

〔观测〕`turn_shape.py --check --player V0` 先解析两个查询和两次释放的目标，再核对控制流与调用外的指令。Linux 原件和 1.96.0 v0 整库均为 183 字节，9 个分支相对落点、48 条非调用且非填充指令相同。原件直调两个查询，整库经 GOT，调用长度和对齐填充不同。两个列表的返回槽相对于调用点栈顶都是 +8、+32。Android 原件用 +0、+24，新 Android 库复用 +8。〔未知〕源码中迭代写法及编译器分区方式。

## 550. 点列相同的两次计算，斜率也相同吗

### 550.1. 六处求值的回归检查

〔逐位〕按 §533 重取 90 例，核对 504 点及 Linux 实参与点列的 309,312 字节。研究单测按首次出现的调用位置区分普通模式两处、微分方程四处，逐例核对六项计数。合计依次为 3,070、532、352、2,866、2,866、2,866。原件的对照仍用 `sampler_oracle.py --check`。`sampler_calls.py --check --player LIB` 另取四例，在两份原件与 §549 的五份新库上复查六处机器码调用。

〔观测〕开发和优化配置各拒绝三项旧检查可漏过的变动。样本 4 的主步和半步计数由 27、3 改为 26、4，样本 6 的四项由 3、27、27、27 改为 6、26、26、26，两者总数都没变。另在隔离源码中让 k2、k3 共用一个调用位置，保留实参和结果，样本 2 即检出。该方法约束 Rust 调用位置与次数，不能据此判断优化器合并了哪些指令。

### 550.2. 逐次检查被拒绝的步长

〔观测〕沿用[验证 §314](#314-房间与接收端分别使用哪套数学库)的两次发射、三个固定前缀。先由 `prefire` 确定开局、起点及文本。完整前缀在原版房间执行，另把相同的函数、起点、翻转、模式和步长传入各映像的解析与采样入口。Linux `0x4ed670` 解析，`0x3c2530` 采样，`0x4eb9d0` 求值。四处斜率调用在 `0x3c262f / 0x3c26f0 / 0x3c2734 / 0x3c276f`，容差判断在 `0x3c27ee`。只为七个标量数学导入切换宿主或 Steam sniper 2.31 的绑定。索引从 0 开始。

| 回放、批次和开局 | 绑定 | 标量调用 | 斜率求值 | 步长试算 | 点数含起点 |
|---|---|---:|---:|---:|---:|
| `1783428287` 批 2，开局 0 | 宿主 | 91,674 | 30,558 | 8,826 | 4,080 |
| 同上 | 2.31 | 91,812 | 30,604 | 8,842 | 4,078 |
| `1783428358` 批 0，开局 0 和 1 各自 | 两种各自 | 87,466 | 43,733 | 13,283 | 3,884 |

〔逐位〕原件直接采样先与房间核对点列、标量调用、第三次斜率的调用号、试算步长和纵向变化量。随后把直接采样作为对照。Linux 1.99.1 普通、录像和 1.96.0 v0 普通各自对六组输入共检查 533,350 次标量调用、236,094 次斜率求值、70,800 次试算及 23,694 点。同一绑定下，参数、返回、试算字段、判断结果和点列均相符，含未通过容差的试算。

〔观测〕第一条轨迹首次不同的点在索引 3,786，首次不同的容差决定在试算 8,201。第二条两种开局各自在点 2,773 分开，所有容差决定仍相同。原件中只把 `exp` 换到另一套绑定，两个方向共六次。每次点列和试算字段都与整体换用目标库相同。斜率参数均相同，返回值仍有不同。第一条由宿主换向 2.31 时有 8 处，反向有 11 处，第二条两种开局每个方向各有 20 处。它们包括被拒绝试算中的 6、7、12 处。〔未知〕历史录制环境、整库在旧运行时的可用性。没有把事后选择绑定计入回放预测命中。

在完整研究工作区用本机离线 Cargo 配置执行，`LIB` 指向一份 Linux 优化玩家库，可重复指定 `--player`。

```bash
cargo build --release --locked --offline --example prefire
M=.reference/steam/sniper-3.0.20261110.268881/x86_64-linux-gnu/libm-2.31.so
.reference/venv/bin/python -B re/tools/sampler_residuals.py --check --negative \
  --binary "$CARGO_TARGET_DIR/release/examples/prefire" --libm231 "$M" --player "$LIB"
```

## 551. 玩家档案从哪里取得文件

### 551.1. 构造、读取与关闭

〔观测〕Linux 2.0.60 的 `new 0x416350` 调 `load 0x4166b0`，Android ARM64 对应 `0x3914f4 → 0x3917d4`。沿实际构造路径执行，两处读取和关闭使用同一栈地址。Linux 的返回地址为 `0x41671e / 0x416e38`，Android 为 `0x391840 / 0x391d9c`。关闭后先释放非空文本，再归还文件引用，随后按需查环境变量。与[先前的释放顺序](#362-档案字符串和文件的生存期)相符。Godot、文件和环境接口用替身，未读取本地玩家的档案。

〔观测〕[读取检查](../tools/profile_read_host.py)把入口处可能传入的文件地址换成两组不同的零填充区。每份库各跑 28 个输入两轮，每轮 20 次打开成功、8 次失败。两原件和四份新库都没有访问这些区域。`8c11ce76` 的四份旧库从外部文件槽首字开始读，写满 24 字节，成功时从槽内 `+8` 读取文件，换到栈上关闭。旧库没有独立 `load` 符号，只测构造路径，未另计独立入口通过。新旧两组各含 Linux 1.99.1 普通和录像、1.96.0 v0 普通、Android ARM64 1.99.1 普通。各组按平台核对档案值，Android 默认锁定，28 例中有 10 例的保存三元组与 Linux 不同。

〔观测〕[写入检查](../tools/name_save_host.py)从 Linux `0x417560` 和 Android `0x392388` 进入。打开失败、写入成功、写入返回假各换两次地址。原件与新库未碰候选外部文件槽，旧库三种路径都先读首字并覆盖整槽。文件事件和档案值相符。〔推断〕这些路径支持让 `new/load/save` 自行取得文件。复原端仅在引擎适配层构造临时文件，读取时不再先移出句柄。可注入的 `read_from/write_to` 和 `change_*` 保留给同一实现的失败路径测试。〔未知〕原作者的泛型、内联属性及全部源签名。编译时要求默认值初始化内联，只用于复现本批观察到的构造边界。

### 551.2. 核对方法

`OLD` 和 `NEW` 为按上述四种构建顺序列出的 Bash 路径数组，文件名均为 `libgw2_rebuild.so`。旧库用上一段指定的提交构建。原件路径和工具环境见[交接说明](HANDOVER.md)。

```bash
P=.reference/venv/bin/python
for t in player_config_oracle profile_platforms; do
  "$P" -B "re/tools/$t.py" --check
done
for t in profile_read_host name_save_host; do
  "$P" -B "re/tools/$t.py" --check --previous "${OLD[@]}" --player "${NEW[@]}"
done
"$P" -B re/tools/profile_name_pair.py --check --player "${NEW[@]}" "${OLD[@]}"
```

## 552. 改名移交缓冲区，点选外观区分预览与保存

### 552.1. 编辑文本的三个机器字

〔观测〕[改名对照](../tools/profile_name_pair.py)在 Windows 2.0.60 找到独立的 `set_name 0x180175550`。20 例含空串、重复输入、多字节文本和有余量的分配。旧名字有分配时先释放，`save 0x180174c10` 入口已经能看到输入的容量、地址和长度，计数仍为旧值，返回后才以 32 位环绕加一。Windows 保存调用用替身。Linux `0x4efd70` 与 Android `0x448d10` 走[编辑回调](#536-外观按钮在进入设置方法前复制字符串)，在持有独占借用时转换文本，将该次转换的 UTF-8 缓冲区移入档案。Linux 每库 20 例，在保存入口截取状态。Android 每库 40 例，其中 20 次保存后用原构造路径重读模拟文件。旧库也能给出相同名字，不能仅凭结果串判定函数参数。

〔逐位〕Android 样例 `a:b` 写出的第一行是 `name: a:b\n`，重读为 `a`。只含空白的名字在本测试的 `USERNAME=fallback` 下重读为 `fallback`。比较范围是模拟写出的 UTF-8 字节与重读字段，不说明输入框能键入所有合成字符。〔推断〕Windows 的三字移交与两端内联路径支持 `set_name(String)`，复原端在取得借用后才转换文本。〔未知〕各平台是否共享相同的内联决策。

### 552.2. 谁借用控制器，何时写档

〔观测〕Linux 皮肤、脸、帽子三个闭包 `0x4f7770 / 0x4f57a0 / 0x4f8c10` 经弱引用分别交给 `0x4f7940 / 0x4f7870 / 0x4f77a0`。原件与三种新 Linux 库各检查 18 次弱回调，12 次进入按钮，6 次因控制器已释放而不派发。逐次核对目标、借用、强弱计数和字符串地址与长度。另从按钮进入，各库 18 例，9 次保存、9 次只预览。Android 只核按钮，未将弱回调计入。复原端让三个正式按钮接收文本，文件由档案取得。锁定时更换预览不会改写保存值。解锁时先存新选择，此时预览还是旧值。

〔观测〕[原件夹具](../fixtures/player_config_truth.jsonl)的 `at_save` 是各样本内累计记录。110 个样本共 119 步，按每例末步共 52 次保存入口，含直接保存 12、改名 12、静音 8、脸 7、皮肤 7、帽子 6。回归现在对每一步的完整保存记录逐字段比较，含打开失败。三份优化库各跑一次[实际回调](../tools/player_profile_order_scene.py)，每份 15 次操作中成功写 10 次、打开失败 4 次、只预览 1 次。[玩家页](../tools/player_profile_scene.py)每份核对 44 个状态和三组各 42 个图标。静音开局另用开发版与原件跑 8 对、每侧 192 步，共用的 WAV 样本比较 130,109 个采样点。三份优化库只测该场景的界面，不计音频或内存对照。

`LINUX_PROJECTS` 为上述两种编译器导入完成的三个优化版项目目录。`DEBUG_PROJECT` 为开发版项目。复跑按钮时只给新库；若要复跑[§536](#536-外观按钮在进入设置方法前复制字符串)的旧切片反例，用 `a06087f5` 作为 `--previous`，不能拿已经传自有串的 `8c11ce76` 替代。

```bash
for i in 0 1 2; do
  "$P" -B re/tools/profile_selection_pair.py --check --player "${NEW[i]}"
  for t in player_profile_order_scene player_profile_scene; do
    "$P" -B "re/tools/$t.py" --check --client "${LINUX_PROJECTS[i]}"
  done
  "$P" -B re/tools/audio_start_scene.py --check --player --ui-only --client "${LINUX_PROJECTS[i]}"
done
"$P" -B re/tools/android_selection_pair.py --check --player "${NEW[3]}"
"$P" -B re/tools/audio_start_scene.py --check --client "$DEBUG_PROJECT"
```

## 553. 电脑玩家在同一回合两次查找士兵

〔观测〕Linux 2.0.60 的 `handle_turn_info_event 0x479520` 先看玩家是否存在、是否还在运算。空闲时 `0x4796bd` 申请通道，随后依次取得障碍、位置、生命、回合、函数、队伍和模式。最后才查这个玩家的士兵记录。沿[结果存储与再次派发](../tools/bot_turn_memory.py)运行，在回合处理期间记录参数、表长、散列调用、控制字节、键比较、挖洞标志和候选向量三字的读写。

| 读取或移动 | Linux | Android ARM64 |
|---|---|---|
| 参数与表长 | `0x479b0b` 参数，`0x479b17` 表长 | `0x4af76c` 表长，`0x4af770` 参数 |
| 第一次散列返回、命中键、读取标志 | `0x479b39 / 0x479b8a / 0x479bba` | `0x4af788 / 0x4af7d4 / 0x4af820` |
| 第二次散列返回、命中键 | `0x479be6 / 0x479c3b` | `0x4af850 / 0x4af8a0` |
| 取出向量并重置为默认空向量 | `0x479c6d..0x479c89` | `0x4af8ec..0x4af8fc` |

〔观测〕Linux 每库九次，空表一次、非空未命中一次、命中七次。原件和新库每份共 16 次士兵键散列，`c21d8e58` 旧库只有 8 次。Android 仅执行最后一次模块访问之后至准备好工作线程参数的指令片段。空表、非空未命中、命中且标志各取一值，共四例，原件和新库各 6 次，旧库 3 次。两端空表都不做散列。旧库在命中时已开始取走向量才读取标志。新库先借用查询标志，再用可变借用查同一个键并取走向量。在各自平台核对读取顺序，未要求两平台的参数与表长读取同序。

〔推断〕两个独立查找与 `get`、`get_mut` 的组合相符，无法据此确认唯一源码写法。取走的仍是该士兵的候选向量，优胜函数留下供下一次比较。Linux 拦截工作线程创建和等待，送回合成候选。Android 没有执行整次派发或取件。研究用 `start_turn` 和离线回放的手动取件仍使用简化接口，不能用其访问次数代表正式回合。

### 553.1. 线程启动前后的接收端归属

〔观测〕[异常清理检查](../tools/bot_launch_cleanup.py)从 ELF 异常表定位清理入口。在七个模块各模拟一次缺失、一次借用冲突，另取障碍锁失败和启动调用展开，共 16 路。前 15 路观察到接收端先于发送端释放。启动时发送端已移入任务，调用所在帧只清理通道的接收端。Linux 原件启动调用为 `0x479da4`，清理入口为 `0x47a08e`，清理接收端的指令和栈位置与之前 15 路相同。

| Linux 样本 | 启动前的接收端清理调用与栈偏移 | 启动调用展开时 |
|---|---|---|
| 原件 | `0x47a2d2 / +0xa8` | 同一处 |
| 本次 1.96.0 v0 | `0x4304ec / +0xb0` | 同一处 |
| 实验变体，先把通道和快照一起作为元组返回 | `0x430509 / +0x88` | `0x4302d3 / +0xc8` |

〔观测〕表内偏移相对各自的栈指针。实验变体也能复现两次查找，但启动时接收端换了位置。正式实现把通道保留在回合方法内。复跑 `--player` 时脚本还要求相反的“清理位置分离”判据失败。若有另行编译的实验变体，可用 `--split` 单列，缺少时输出 `SKIP`。检查使用模拟展开标记，未创建线程，未在宿主实际展开。绑定不同编译器的启动参数时，线程名缺省的字为 1.96.0 的 `1 << 63` 或 1.99.1 的 `u64::MAX`，按编译器标记选择，不能任取其一。

## 554. 电脑玩家收件后何时读取玩家编号

〔观测〕[单桶对照](../tools/bot_result_key.py)从 Linux `0x4785f0` 和 Android `0x4ae624` 进入。没有任务时不取件也不读号。任务尚未完成时只试收。收到结果后先格式化并记录士兵记忆，再独占借用事件队列。借用失败时已记录士兵结果，尚未读取玩家号，两份原件均到 `src/graphwar_computer_player_manager.rs:245:42`。这是人为持有借用的输入，未在真实对局观察到冲突。

| 成功路径 | Linux | Android ARM64 |
|---|---|---|
| 试收入口 | `0x3f99e0` | `0x42e87c` |
| 第一次独占，随后读取玩家号 | `0x478cab / 0x478cb3` | `0x4aeafc / 0x4aeb04` |
| 归还后第二次独占 | `0x478d08` | `0x4aeb48` |
| 取出线程句柄 | `0x478d44` | `0x4aeb7c` |

〔观测〕两次独占分别追加更新请求 34 和开火请求 32。旧库在发起试收前已经读号，等待和冲突时也读。改为迭代时保留键的引用，在构造请求时解引用。两份原件、新旧各五份库每份四例，新的成功路径和原件都只实际读取一次该键。模拟器替代试收，成功时止于取出句柄，失败时止于借用冲突入口。后续等待与清理另见[验证 §283](#283-机器人启动通道与收件顺序)。未由这一差异推出常规对局会选错玩家。

### 554.1. 复跑

`OLD` 和 `NEW` 两个 Bash 数组依次放置 `c21d8e58` 与本次的 Linux 普通、录像、1.96.0 v0 普通、Android ARM64 普通、Linux 1.96.0 旧式符号普通库。未特注时为 1.99.1。第五份只用于收件检查。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/bot_turn_memory.py --check --trace --previous "${OLD[@]:0:4}" --player "${NEW[@]:0:4}"
"$P" -B re/tools/bot_result_key.py --check --previous "${OLD[@]}" --player "${NEW[@]}"
"$P" -B re/tools/bot_launch_cleanup.py --check --player "${NEW[2]}"
```

〔观测〕同轮 Android 的 `ready` 编译结果在 `0x3dc4c4` 保存 `x21, x26`，`0x3dc598` 暂存 `x21`，到 `0x3dd0b4` 用 `x20` 取回。先前检查器假定存取寄存器相同。[检查器](../tools/android_ready.py)现核对节点的两个字、前四处类型转换参数和第五处的保存槽与重读顺序。可运行 `"$P" -B re/tools/android_ready.py --check --negative --player "${NEW[3]}"`。该差异在生成指令与检查器之间，没有据此改动界面逻辑。

## 555. 后端诊断是否改变玩家执行

〔观测〕Linux 2.0.60 的后端帧在 LAN 之后处理房间目录，释放时先断客户端、再停服务端，见[§231](#231-后端释放时的断开与停服)与[§317](#317-后端与两个房间目录的返回区)。在本机重跑 [Linux 和 Android 的后端帧](../tools/backend_frame_oracle.py)，每端 128 种槽位组合有 340 次访问。开发库另用 [Rust 测试跟踪](../tools/backend_frame_trace.py) 核对其中 312 次访问的借用状态和发布房间信息的 12 帧 46 次访问，均无差异。后者只计跟踪器挂到的函数。

〔观测〕旧开发版用 `OnceLock<Mutex<HashMap<usize, BackendDiagnostics>>>` 同管 LAN 与房间目录。即使空后端析构也可能触发首次建表。现在两处记录在 [lan_runtime.rs](../scaffold/lan_runtime.rs) 按订阅表的分配地址独立保存，静态有序表不取随机种子。空轮询不创建记录，收到包或广播成功也无需另建目录的错误槽。每次启动目录连接另给工作线程一个错误槽，停掉的线程不能写入下一次连接的错误槽。网络处理路径保留共同的 `broker.process()`，仅开发配置读取统计结果。

〔观测〕对照中去掉清理守卫，持有连接处理器的共享借用时释放后端，断开冲突触发展开，两张表都残留记录。恢复守卫后，同一借用冲突仍报错，两项均已移除。测试用弱引用保留原分配，避免并行分配复用地址。另验在线程局部所有者析构时仍能清理。守卫只保存键，断开和停服时不持表锁，也不提前清空客户端、服务端或回放槽。〔未知〕正常退房时能否形成这个借用冲突。

### 555.1. 哪些字节相同

〔逐位〕用相同命令在 `f12595a0` 和本批各生成四份 Linux x86-64 玩家库。[逐节核对](../tools/player_elf_sections.py)的每对 `.text` 完全一致。28 个 `SHF_ALLOC` 节的布局相同，文件内容仅 GNU build ID 和 `.data.rel.ro` 有差。后者的 13 个差异字节全部落于 `src/graphwar_backend.rs` 的 12 处 `panic::Location` 行号，两端文件名、列与对应源码整行相同。定位从 `532:60` 移到 `498:60` 改了两个字节。负例分别改副本的一字节指令和列号，均拒绝。整库哈希不同，符号表等非装载节不在这项判据内。

| Linux 玩家库 | `.text` 字节数 | `.text` SHA-256 前 16 位 |
|---|---:|---|
| 1.99.1 普通 | 5917985 | `c7121be73c9280fd` |
| 1.99.1 录像 | 6504273 | `54dc655d5cc0aea2` |
| 1.96.0 v0 普通 | 5959809 | `9e1454825b144c85` |
| 1.96.0 旧式符号普通 | 5960017 | `15e7d5ac2aa6afc3` |

〔观测〕[房间目录返回检查](../tools/broker_tick_return.py)原先只识别独立后端尾跳与内联到根节点的调用。当前普通和录像库都在独立后端内 `call`，返回后只回收栈空间、弹出六个寄存器并 `ret`。两份库的调用点分别为 `0x4c25f8`、`0x464638`，进入处理器时 RSP 比后端入口低 `0x80`。`f12595a0` 已如此。`0855692b` 的两个样本栈差为 `0x90`。原件在 `0x516177` 尾跳，栈顶为后端调用者的返回地址。1.96.0 v0 库在根节点 `0x3c134d` 调用，再释放后端独占借用。见 [C-37](CONFLICTS.md)。

〔观测〕调用形态分开指定。`--backend-call` 额外检查整段收尾指令、返回地址和实际栈差。默认检查仍拒绝这种独立普通调用。三批各三库逐份比对 29 帧，含 24 帧目录事件。内层连接仍接收单独的批次返回区，外层接收者在 RDI，未发现开发统计值回传。另取历史尾跳、根节点内联和带统计返回区的旧库作对照，五次错选调用形式均拒绝。§317 已记录的意外事件处理差异仍在。未访问公网目录。

### 555.2. 复跑

`OLD`、`NEW` 按上表次序列出 Linux 库，`REV` 为本批提交号。使用与本批相同源码的工作树时可去掉 `--after "$REV"`。帧跟踪在隔离回环环境运行，普通玩家库需保留符号。

```bash
P=.reference/venv/bin/python
for t in backend_drop_oracle backend_lan_oracle backend_frame_oracle broker_lifetime_oracle backend_frame_trace; do
  "$P" -B "re/tools/$t.py" --check
done
for i in 0 1 2 3; do
  "$P" -B re/tools/player_elf_sections.py --check --negative --before f12595a0 --after "$REV" \
    --source src/graphwar_backend.rs --locations 12 --previous "${OLD[i]}" --player "${NEW[i]}"
done
for i in 0 1 2; do
  args=()
  if [ "$i" != 2 ]; then args+=(--backend-call); fi
  "$P" -B re/tools/broker_tick_return.py --check --player "${NEW[i]}" "${args[@]}"
  "$P" -B re/tools/lan_tick_return.py --check --player "${NEW[i]}"
  "$P" -B re/tools/backend_subscription_player.py --check --require-boxed --player "${NEW[i]}"
done
cargo test --offline -p gw2-rebuild --lib lan_runtime::diagnostics_tests
```

## 556. 双进程开局的先后与开发版建表

〔观测〕[场景跟踪器](../tools/hashmap_order_runner.py)原先让房主和远端分别等待固定帧数。两进程推进速度不同。用 `f12595a0` 开发库一次、本批开发库三次，四份远端记录中 `GameStateInfo(WaitingForFunctions)` 均早于 `remote_in_setup`。例如第一次对照，原件按同一进程序号在 210 收到 `Setup`、259 标记、309 收到开局，开发库则是 265 收到 `Setup`、361 收到开局、441 标记。不能跨进程比较这些序号的绝对值。

〔观测〕房主现在仍等原定帧数，再等同组临时目录的确认文件。远端必须在标记时仍看得到准备页。跟踪器独立检查远端接收记录中只有一次准备和一次开局，且唯一标记严格落在两者之间。四组旧记录中，原件四份通过、开发库四份被拒。相同库配比复跑四次，两侧八份均符合。每份主线程由 `force_update_cb` 标记的 `regex::GroupInfo` 在加入、准备、播放三阶段各为 0、26、1 次。旧四份开发库分别有 7 或 8、25、1 次。保留原三联组规则，没有新加允许剔除的阶段。

〔观测〕[调用栈归类](../tools/hashmap_order_analysis.py)还修正了两种开发库漏识别。延迟绑定表的显示名在值类型中间截断，改为截断前核对完整 `ClassMethodKey → ClassMethodBind` 构造帧和紧邻的 Core、Servers、Scene、Editor 加载函数。四个调用点限启动期。接收统计的 `HashSet<u16>` 和三张表要同时核对默认构造与最先出现的项目调用者 `LiveClientDiagnostics::default`。专门更换类型后缀、调用者或阶段的反例均未获得相应归类。

〔观测〕两份开发库的 `p1_mid` 首房、次房服务端分别为 137、140 次，主线程游戏部分各 402 次。开发库绑定层各 50 次，原件 32 次。§555 的后端和 §557 的特效诊断表改用有序表后，开发诊断单列计数从 45 变为 43。完整 11 个开发场景通过，不足以解释[此前的单次顺序差异和缺失终态](CONFLICTS.md)。普通库、录像库的严格检查仍要求诊断建表为零。

在独立回环网络中使用分别已导入的客户端目录。完整比较保留每个线程的随机种子推进量、服务器和搜索线程顺序、主线程非轮询事件及允许的轮询三联组。开发库与发布库验收条件分开。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/hashmap_order_scene.py --check --client "$DEBUG_CLIENT" --all --p1-tail
for client in "$PLAYER_CLIENT" "$VIDEO_CLIENT"; do
  "$P" -B re/tools/hashmap_order_scene.py --check --client "$client" --all --strict-main --p1-tail
done
```

## 557. 特效断开后的时钟与计时标签

〔观测〕[特效时钟](../tools/effect_idle_clock.py)在 Linux 原件 `0x4e2f80` 运行四种特效。先 `ready` 后连接的原件路径，每类有组时观测到 9 次时钟访问，断开后各四帧为零。另用先装客户端再 `ready` 的顺序配对原件与 §555 表中前三份玩家库。每份 4 种特效各测暂停和运行，共 8 个有组帧、32 个断开帧，其中 16 个断开帧模拟时钟已被独占。两种准备顺序分别记录，未做等价推断。

〔观测〕监视 `EffectDrawer+104` 缓存的 `Rc` 起点相对 `+16..+91` 字节。活动帧暂停时有 9 次访问，运行时 11 次，原件在 `0x4e32fe` 读 `+88`。原件经 `0x9ba990 → 0x5147f0` 真实停止客户端，玩家库经 `on_stop_client`。时钟强引用数从 2 降到 1，第一帧才清空组表。每个断开帧均寻根、按名查找、绑定、请求重绘各一次，旧时钟区读写均为零。计数只含所监视的客体指令，不包括宿主读取。没有据此推断实际游玩时另有独占者。

〔观测〕旧开发版即使没有预约特效也会提前读钟。现在先看预约表，确有任务才在释放表借用后读钟，再查一次以处理回调期间被清空的记录。玩家版不编译预约逻辑。时钟探针按 ELF 中的编译器信息选择空值检查，1.96.0 的 `Option<Instant>` 用纳秒字 1000000000，1.99.1 用 `0xffffffff`。另验漏重绘、重复查找、残留组、停止后读钟、漏读活动刻和错误借用宽度，六种记录均拒绝。

### 557.1. 计时与历史刷新分别取当前刻

〔观测〕[标签与刷新](../tools/panel_refresh_clock.py)从原件 `0x3dcbb0` 进入，`0x3dccd6` 第一次读钟，写标签后在 `0x3dd0ad` 再读。限时只取截止刻，无期限再查回合上限，有上限才查当前回合。人为在写标签时改刻，截止设为 3730，计划刷新设为 131。130 → 131 时标签 `01:00` 且刷新，131 → 130 时为 `00:59` 且不刷新。第二个方向是边界输入。未证明实际写标签能导致这种重入。

〔观测〕原件和三份玩家库各 24 帧的计时调用、读钟顺序和清除行为一致。偏差在[研究模型](../scaffold/play_screen_model.rs)。抽取同一段模型在 1.96.0 和 1.99.1 分别对照，旧版复用第一读，标签文字均相同，刷新和清空各反向 12 次，多读上限 8 次和回合数 16 次。修订后这几项均无差异。[常规时钟回归](../tools/panel_clock.py)另查 16 个实录到达点、28 个合成步骤和无客户端分支。

```bash
P=.reference/venv/bin/python
for t in effect_idle_clock panel_refresh_clock; do
  "$P" -B "re/tools/$t.py" --check --player "${NEW[@]:0:3}"
done
for lib in "${NEW[@]:0:3}"; do
  "$P" -B re/tools/effect_group_lifetime.py --check --player "$lib" --negative
  "$P" -B re/tools/panel_clock.py --check --player "$lib"
done
cargo test --offline --test play_screen_slice1_truth timer_precedes_a_fresh_clock_read_and_skips_unused_turn_fields
cargo test --offline --features gdext-bindings --lib empty_effect_schedule_does_not_borrow_the_cached_clock
```

## 558. 选关三次借用的接收者

〔观测〕[七处函数的直接位移](../tools/level_root_slots.py)只统计指令中显式写出的 `+0x1668`。Linux 和 Android 初始化各写一次，位置为 `0x3a2ab2`、`0x39a430`。两端 `ready`、`process`、`process_button_pressed` 分别读 9、13、44 次。下表三项后端方法均未见同位移操作。Linux 另以 `0x9bac98 → 0x3c2530` 验证解析器。统计未覆盖别名或整块写入，次数也不代表单次执行经过的路径。

| 按钮中的操作 | Linux 取引用 | Android 取引用 | 借用失败指向 `src/graphwar_root_node.rs` |
|---|---|---|---|
| 启动服务端 | `0x3b2b31` | `0x3a8dac` | `225:34` |
| 建本地连接 | `0x3b2b66` | `0x3a8ddc` | `226:34` |
| 设置关卡 | `0x3b2b8e` | `0x3a8e04` | `228:34` |

〔观测〕[原件按钮和后端联跑](../tools/level_backend_chain.py)中，根引用只初始化一次。Linux 从 `0x3b0830`、Android 从 `0x3a6d48` 所属按钮方法进入选关片段。每端先单独试一次成功，再在同一实例上试无端口和恢复端口两次。六次均连续得到同一分配的三次独占借用，每次都在下一次之前释放。成功时两条客户端事件的标签依次为 30、22，服务端只收到一次 `level_1`。无端口时仍进入设置关卡方法，没有这两条事件或关卡命令。字段写入涉及后端内部槽，根节点副本未被改写。故意轮换源码行号的 6 份记录，以及多出派发、读错地址、用错接收者、少一次释放或缺一次写入的 30 份记录均被拒绝。

〔未知〕端口回报、线程启动、准备好的玩家和引擎边界使用替身，未覆盖后台并发写入。另跑[途中轮换](../tools/level_key_sites.py)时五份原件仍依次取 A、B、C。§555 的 1.99.1 普通、录像库都取 A、A、A，1.96.0 v0 库取 A、B、B。沿用三个独立借用，保留 [C-33](CONFLICTS.md)，未向游戏加入强制重读。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/level_root_slots.py --check
"$P" -B re/tools/level_backend_chain.py --check --negative
"$P" -B re/tools/level_key_sites.py --check --negative \
  --player "${NEW[0]}" --player "${NEW[2]}" --video "${NEW[1]}"
```

## 559. 名字模块与定位文件分别查证

〔观测〕在 `3df8e28f`，`impl_audit.py` 从模块说明中已移走的方法表读到零组类型，于是 56 条都显示 `not-in-symtab`。另两条没有原名。历史方案保留在[预注册记录](../fixtures/impl_mismatch_plan.txt)。[现行核对](../tools/impl_audit.py)只从 [Android 2.0.60 台账](../fixtures/denom_outside.tsv)取地址、模块、类型、方法与符号类别。1,244 个地址中有 572 条 `business`，按后三个名字字段合为 445 族。Linux 的位置、落点和判词不参与建索引。

[地址表](../fixtures/impl_mismatch.tsv)限定在 Linux 的 58 个 F1 地址落点。按现有名字查有 56 行命中，合为 15 族，对应 Android 59 个不同地址。比如 4 条 `get_node_by_name` 共指向一个名字，Android 有 11 个同名实例。换用 `panic::Location` 的主文件查，只余 53 行。`0x515590`、`0x5159a0` 的位置指向客户端，`0x4c1ae0` 指向纹理加载器。三处名字分别指向后端两种连接和准备页清理。`0x438880`、`0x444fd0` 无原名，不据此归到自由函数。L3 只标[已有接收者记录](../annotations/graphwar_game_state_manager.md)中仍属这个集合的 `set_lock` 与 `set_name`。

〔观测〕[独立查符号与按钮调用](../tools/impl_symbol_sites.py)用 Android ELF、Windows COFF 和两份 Mach-O 的符号重查。表中第二列按 Linux 行计，同名的不同实例可重复命中同一族。五份按钮体中，按指令地址排列，相关调用均为本机连接、清理、远端连接、本机连接。Linux 通过 `0x9baa90` 和 `0x9baab0` 两个槽分别调用两种连接。Windows 的位置集合在这 58 行里只把 `0x18012f7b0` 对到 `0x515590`。

| 2.0.60 样本 | 同名族数和命中行数 | 本机连接内查端口的调用与目标 | 另一个启动入口 |
|---|---:|---|---|
| Linux x86-64 | 比对基准 | `0x5155ad → 0x44f2b0` | `0x5148a0` |
| Android arm64 | 15 族、56 行 | `0x40786c → 0x482a5c` | `0x406c64` |
| Windows x86-64（VA） | 15 族、56 行 | `0x18012f7cb → 0x18016fac0` | `0x18012e530` |
| macOS x86-64 | 13 族、54 行 | `0x311e1 → 0x31ea0` | `0x30760` |
| macOS arm64 | 14 族、55 行 | `0x14964c → 0x14a228` | `0x148bd4` |

〔观测〕[C-08 两条说明](../fixtures/c08_adjudications.tsv)已区分取端口与启动。五份本机连接都直呼 `get_server_port`。[连接路径](../tools/backend_connect_paths.py)另查端口有无和换入客户端的顺序。相同扫描器未在远端连接内看到上述两个目标的直呼。检查范围为直接调用和 Linux、Windows 的 RIP 相对调用槽，未据此排除间接路径。〔未知〕这些同名结果不足以推出每一份泛型实参或机器码归属。保留 56 个 Linux 推断名和三处文件冲突。判词和分母均未变。

```bash
P=.reference/venv/bin/python
"$P" -B re/tools/global_triage.py --denom-outside --check-ledger
python3 re/tools/impl_audit.py --check
"$P" -BO re/tools/impl_symbol_sites.py --check
"$P" -B re/tools/backend_connect_paths.py --check
python3 -m unittest discover -s re/tools -p 'test_batch4_accounting.py'
```

## 560. 归档名字与导出脚本的反例

〔观测〕从 `e11ed015` 的旧表和 `3df8e28f` 的[模块清单](02-module-map.md)提取的 78 个名字顺序相同。按 ASCII 裸名排序，每项末尾加 LF，SHA-256 为 `e2b833160821f6f07b1d5e8e4bfa55932ae5c8f366b1e05cc2b75665edd5a585`。这份清单来自 2024 年的 Linux x86-64 记录，当前只查历史文本。Android 2.0.60 的 82 个模块由另一份实物重算。[矩阵](../tools/coverage_matrix.py)的 PC5 先核对归档本身，再核对包含关系。把 `axis_drawer` 换成表内的 `backtracer` 或表外的 `graphwar_ban_list`，旧检查都接受，现均拒绝。12 个示例和握手引用改指 `re/scaffold/`。在副本中分别移除 `api.rs` 和 `offline_handshake.rs`，全表校验均拒绝。

〔观测〕[玩家副本检查](../tools/check_player_export.py)还按桌面装配规则核对 44 个视图链接和一个广告占位链接。在临时副本与来源清单同时替换 `AdContainer.gd` 使它指向 `ButtonGrid.gd`，或让 `Ad_holder.gd` 选到移动端脚本。两种错链都能解析到随附的普通文件，逐文件比对也一致。新增检查在 Linux 的符号链接及 Windows 目标文本模拟上逐一拒绝。此处未用移动端广告服务。

```bash
.reference/venv/bin/python -B re/tools/coverage_matrix.py --check
python3 -m unittest discover -s re/tools -p 'test_player_export.py'
```

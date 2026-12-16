# gw2-rebuild — Graphwar II 源码级复原工程

本仓库是数学益智游戏 **Graphwar II** 的源码级逆向复原工程，基于官方客户端核心库 `libgraphwarrust.so`（Rust + Godot 4.7 GDExtension）的静态反汇编与运行时观测，力求在**模块划分、函数边界、数据结构与行为语义**上还原原始源码，并提供清晰可读的机制文档。

- **与上游分析仓库的关系**：[`graphwar2-analysis`](https://github.com/Cmd-GZ/graphwar2-analysis) 存放逆向报告与对拍脚本；本仓库（`Cmd-GZ/graphwar2-rebuild`）存放复原后的 Rust 源码、客户端工程、验证夹具与技术文档，两者互不包含。
- **版权与素材边界**：本仓库**不包含任何官方美术、字体、音频等版权素材或二进制导出包**（`.svg` / `.ttf` / `.png` / `.ctex` / `.pck` 等均在 `.gitignore` 中）。需要使用者自备正版游戏的 `Graphwar.pck`（或官方二进制包），通过仓库内脚本本地提取资源后方可构建和运行客户端。

**[试玩与一键构建](client/README.md)**　Windows x64 双击 `build.cmd`，选择自己的 2.0.60 `Graphwar.exe` 或原版 ZIP。以后双击 `play.cmd`。Linux x86_64 可运行 `./build.sh "/path/to/Graphwar.pck"`。需要[导出回放视频](client/README.md#保存回放视频)时可加 `--video-codecs`，另需本机 C++ 和 libclang。

> **试玩前请留意日志隐私。** 原版与复原端默认在所有 IPv4 网卡监听 TCP 46868。能连到该端口的人无需登录就能读取 `/log`，其中可能有截图路径和本机用户名。端口被占或传入 `--logger-port 0` 时会换用系统分配的端口，服务仍在运行。请限制游戏进程的入站访问，避免把调试端口映射到公网。

## 项目边界与进度说明

在阅读进度数字之前，有两条核心前提需要明确：

1. **客户端控制器层已完成原版化切换，但源码级复原仍按原版函数分母判定**：原版 `.pck` 中的 105 个 `.gdc` 仅包含小控件和移动端 AdMob 插件，所有主要界面控制器（如 `graphwar_root_node`、`play_screen_control`、`entity_drawer`、`player_screen_control`）都位于 Rust `.so` 中。经过 Wave 2–4 切换，**`client/scenes/main.tscn` 已与 `recovered-src/main.tscn` 逐字节一致，`client/src/` 下的 GDScript 仅有 44 份原版视图脚本 `views/*.gd`（0 份仿制 GDScript 控制器或外壳脚本），全部 15 屏与四模式 60 Hz 运行时均由原版同名 Rust 控制器驱动**（[docs/CONFLICTS.md](docs/CONFLICTS.md) C-15 已关闭）。切勿将整端切换等同于 13,503 个原版函数全部复原完成，剩余函数边界与管理器细节缺口仍以 `fixtures/function_coverage.tsv` 与 [docs/161-manager-gaps.md](docs/161-manager-gaps.md) 为准。
2. **测试条数不等于复原进度**：`cargo test` 与客户端 `selftest` 属于回归保护，只能保证改动不破坏既有实现。复原进度以原版二进制函数分母和外部物证（反汇编地址、真实抓包、真机渲染帧、原生机器码对拍）为准。

> 关于文档整理与跨平台证据中尚未裁定的分歧，集中登记在 [docs/CONFLICTS.md](docs/CONFLICTS.md)。

## 当前进度概览

所有统计数字均可通过仓库内命令直接复算（外部参考件位于被忽略的 `.reference/` 目录）：

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target

python3 tools/function_coverage.py --stats
python3 tools/check_status.py
COVERAGE_MATRIX_UPSTREAM=$PWD/.reference/upstream \
COVERAGE_MATRIX_PYTHON=$PWD/.reference/venv/bin/python \
python3 tools/coverage_matrix.py --check
```

**如何读进度**　A、B、B′、D_A 的分子都只算 Linux 归属表中的 F1。固定 527 行、101 条排除项与 Android 的 132 个源码组，B 和 D_A 已分别达到当前上限 100.0% 和 64.6%。新增表外入口不会改变它们。源码边界、实际行为和剩余工作量须另行评估。详见[统计口径](docs/00-status.md#21-函数级进度)。

| 维度 | 当前状态 | 说明 |
|---|---|---|
| **函数级指认率** | A `426/527 (80.8%)`，B（剔除 `na`）`426/426 (100.0%)`，B′（只剔强 `na`）`426/433 (98.4%)`，D_A（只扩充分母）`426/659 (64.6%)` | 类型检查通过 `M1_strict = 424/527 (80.5%)`，全部 F1 按文件与行号去重为 `311/527 (59.0%)`。泛型实例可能共用一个落点，独立源码边界需另证。 |
| **函数缺口分档** | `F1 = 426` / `F2 = 0` / `F3 = 101` / `F4 = 0`，`na = 101` | 旧规则的 F1 和类型检查均含两条已证伪的注册器误配，见 [C-23](docs/CONFLICTS.md)。F3 的 101 条均已排除。按名入口 11 个均有类型与原版调用证据，旧台账排除其中 7 个，见 [C-20](docs/CONFLICTS.md)。[验证方法](docs/06-verification.md) 记录证据范围。 |
| **模块级覆盖** | 模块粒度 `82/82`（66 `scope=graphwar` + 16 `other`） | `graphwar_id_maker`（逐位）与 `time_probe`（观测）在原版 `.symtab` 中 `FUNC = 0`，对 527 函数分母贡献为 0 行；527 个可归属函数占 Ghidra 全部 13,263 个 `.text` 函数的 4.0%。 |
| **管理器接线** | 客户端 22 槽、69/69 条订阅。演示装配单列，其中 20 槽直接使用复原类型，回合与历史使用独立探针。 | 见[管理器接线台账](docs/161-manager-gaps.md)。 |
| **表外入口与候选** | Linux 全局表记录 546 个实现入口（426 + 118 + 2），另有 249 条待查线索。Android 有 132 个无项目行号的源码组，含 131 组同类型方法、1 组自由函数、0 组分层锚点、0 组待核查。 | 两平台统计单位不同，不能相加。见[三种 `real-missing`](docs/00-status.md#三张表中的-real-missing)、[类型复核](docs/06-verification.md#56-安卓源码组归属与关卡预览表)和[后续核对](docs/06-verification.md#116-随机障碍与正态分布)。 |
| **符号命名** | 在 527 个起点中，312 条采用 v2 锚定，52 条采用 Android 位置键补名。 | 按 `fixtures/function_coverage.tsv` 的名称来源统计。符号来源与实现指认独立，见[模块地图](docs/02-module-map.md)。 |
| **网络协议** | `74 / 74` 事件字段、74 条判别值、7 个线上枚举全集已闭合 | 详见 [docs/07-protocol.md](docs/07-protocol.md)。 |
| **回放三轴对拍** | 内容命中 `fire` 652 / `batch` 652 / `batch_conv` 652（各 1080 批），事件种类序列均为 1080/1080。延迟死亡 `fire` 和 `batch` 各 368/380，`batch_conv` 348/380。挖洞点各 207/294。 | 401 份冻结回放中有 282 份含发射。三轴独立核对 874 条死亡排期，范围与差异见[验证 §64](docs/06-verification.md#64-实体移除与死亡排期)。 |
| **回放录制端对照** | `fire/default --recording` 逐批对照收包解码 784/1080、录制重算 923/1080、再加开局单一候选坐标推断 1010/1080。 | 保留原始三轴。使用观测炸点的接收端复核、穷举出生点的相容性分析与前向分数分别登记，见[验证 §65](docs/06-verification.md#65-房间终点与录像终点)。 |
| **客户端像素对拍（Wave 4 历史样本）** | 9/9 静态与核心屏（`menu` / `campaign` / `level_popup` / `player_skins` / `player_faces` / `player_hats` / `lan_lobby_local` / `replay_lobby` / `endgame_popup`）为 `0 px`；`replay_play` / `replay_end` 为 `856 px (0.0384%)` / `1,126 px (0.0506%)`；活体 60 Hz 实局 `match_play` 为 `1,611 px (0.0723%)` | 限定于[当时截取的画面](docs/16-client.md)。桌面渲染器和曲线抗锯齿另见[实测](docs/06-verification.md#45-函数曲线的实际渲染结果)。 |

## 目标二进制规格

| 文件 | 角色 | 规格 |
|---|---|---|
| `libgraphwarrust.so` | Rust GDExtension 核心库（包含全部玩法逻辑） | Linux x86-64，10,227,896 B，stripped，sha256 `9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187` |
| `Graphwar.x86_64` | Godot 4.7 导出模板 | 73,433,400 B |
| `Graphwar.pck` | Godot pack v4 资源包 | 692 个文件（105 `.gdc`、31 `.scn`、167 `.ctex`、7 `.fontdata` 等） |

- **函数边界基准**：采用 Ghidra 识别的 13,503 个函数（其中 13,263 个位于 `.text`）。旧版 Godot 4.2.2 构建不是本工程目标。
- **地址约定**：本仓库文档和工具输出中的地址默认均为 **ELF 虚拟地址（vaddr / RVA）**。Ghidra/REA 反编译文本中的 `FUN_` / `_DAT_` 地址等于 `vaddr + 0x100000`，换回本仓库地址时减去 `0x100000`。

## 各子系统复原现状

证据等级沿用四档：**逐位**（与真二进制逐字节/逐位对拍）、**观测**（有反汇编地址、抓包或真机画面依据）、**推断**（有间接依据并说明缺口）、**未知**。

| 子系统 | 状态 | 核心证据与范围 | 剩余缺口 |
|---|---|---|---|
| 函数语言、求值与 `to_text` | 逐位 | Linux 原版 CPU 直调 7,106 个构造式与 16,821 条回放原文，167,489 次求值一致 | 函数链负号与补零机制、7 个模拟器 NaN 位差见 [docs/03](docs/03-function-language.md) |
| 弹道采样（等弦长二分 + RK4） | 逐位 | 224 条夹具与原生机器码逐位相等；服务端步长 `0.01` | `chord2 = NaN` 分支等价性未单独实测（[docs/04](docs/04-path-sampling.md)） |
| 障碍掩膜、碰撞与挖洞 | 逐位 | 光栅化与 `is_occupied` 逐字节一致；摧毁固定挖 `r = 0.5` 圆洞 | 个别圆边像素边界（[docs/08](docs/08-plane.md)） |
| 命中判定与防自伤 | 逐位 | 统一 `SampleInterleaved` + 原始 `out.stop` + `A/D/H/E/F` 精确延迟提交；严格 `distance < radius`；按实体 ID 排除射手 | [C-01](docs/CONFLICTS.md) 已关闭。离线冻结回放的三轴内容命中见上表，差异归因见 [C-13](docs/CONFLICTS.md) 和[命中流程](docs/05-shot-pipeline.md)。 |
| 回合状态机、生命与胜负 | 逐位 / 观测 | 6 状态 7 事件迁移一致；唯一胜负规则为某队无存活实体（含靶子）或回合上限耗尽；并列命中按无符号 `u32` `step_index` 稳定排序去重 | [C-02、C-11](docs/CONFLICTS.md) 已关闭。[C-06](docs/06-verification.md#138-缺少生命记录时的显示与命中) 已核实生命表缺项时仍可显示实体，命中判定要求明确存活。自然联机中全程缺项的样本仍未知。见[回合](docs/14-turn.md)与[生命](docs/15-target-life.md)。 |
| 网络协议与事件编解码 | 逐位 / 观测 | 74/74 事件全字段、74 判别值、7 个枚举全集；官服实抓 1,717 帧校验通过；双端远端分发（`0x3dee00` / `0x3e2830`）机器码对拍 310 场景全过 | 个别边界事件未在实战中全部触发（[docs/07](docs/07-protocol.md)） |
| 服务端循环与 Broker | 逐位 / 观测 | 活体双栈 TCP `game_server_thread` + LAN UDP `42968` + Broker 客户端已接入；`_scaffold/broker.rs` 为自建房间列表服务端 | 多客户端竞态与断线重连覆盖不全（[docs/09](docs/09-network.md)） |
| 关卡生成与 21 关战役 | 逐位 | 散布模式 13/13 逐位复现；21 关标题、描述、参数与 5 关靶子部分命中复原（C-04）三平台逐位闭环 | 中心单障碍样本较少（[docs/10](docs/10-campaign.md)、[docs/11](docs/11-levelgen.md)） |
| AI 进化与难度映射 | 逐位 / 观测 | 71 组参数、67 组随机化输入。两种搜索模式的 30 组受控 Linux 线程输入，逐项核对 1,252 次评分与 132 个返回个体 | 自然对局的熵与调度未知，见 [搜索过程](docs/13-ai.md) 和 [复跑方法](docs/06-verification.md#17-电脑玩家的完整搜索) |
| GDExtension 与跨平台构建 | 观测 | Godot 4.7.2 注册成功（原版 12 类 + 自建 3 类）；Windows/Android 可交叉编译，Windows 11 客体已验证离线构建和主菜单 | 跨平台真机全流程与历史 `ln` 舍入来源仍待核对（C-12，[docs/18](docs/18-build.md)、[docs/19](docs/19-android.md)） |
| 资源提取与音频播放 | 观测 / 逐位 | 692 个包内文件 MD5 校验通过；活体 `GraphwarAudioControl`（5 静态音量槽 + `humm` 合成器 + 总线静音）已挂载 | 剩余音频边角触发点复核（[docs/17](docs/17-resources.md)） |
| Godot 客户端 | 逐位 / 观测 | 纯原版 `main.tscn`、名字标签、20 份屏幕与条目场景、44 份原版 `views/*.gd`，全部 15 屏与四模式 60 Hz 运行时由原版 Rust 控制器驱动，`client/src/` 0 份仿制 GDScript（C-15 已关闭） | 仍需检查多个入口共用的实现、管理器调用与实际绘制路径（[docs/16](docs/16-client.md)、[docs/161-manager-gaps.md](docs/161-manager-gaps.md)） |

## 常用验证命令

```bash
python3 tools/check_doc_refs.py                       # docs/16 节号与全仓引用检查
python3 tools/docsec.py check docs/06-verification.md # 节号结构检查
python3 tools/coverage_matrix.py --check              # 模块覆盖矩阵校验
python3 tools/function_coverage.py --check            # 函数覆盖率台账校验
cargo test --offline                                  # 核心单元测试
cargo test --offline --features gdext-bindings        # GDExtension 绑定测试
HOME=$PWD/.agent-work/fakehome bash client/run.sh selftest
```

## 对外接口

供客户端与测试调用的接口（`GW2Rebuild` 门面与 C ABI 均为对拍和桥接新增，不是原版对外接口面）：

- **GDExtension 方法**：`GW2Rebuild.path_calculate(expr, x0, y0, direction)`、`GW2Rebuild.hit_test(points, obstacles, soldiers)` 等（详见 [docs/18-build.md](docs/18-build.md)）。
- **C ABI 符号**：`gdext_rust_init`、`gw2_parse_len`、`gw2_shot_points`、`gw2_correction`、`gw2_rasterize`、`gw2_is_occupied`、`gw2_simulate`。

## 目录结构

```text
src/            Rust 复原源码（文件名对应 82 个原版模块；自建桥接与工具统一放在 src/_scaffold/）
tests/          对齐真二进制与回放夹具的验收测试
fixtures/       纯文本真值夹具与统计台账
tools/          静态分析、对拍、资源提取与校验脚本
examples/       命令行工具（serve_match / replay_attrib / batch_conv / ai_explain 等）
client/         Godot 4.7 客户端工程（入口 `scenes/main.tscn`、`name_label.tscn`、20 份屏幕与条目场景及 44 份原版 `views/*.gd` 已回收，全部界面与四模式由 Rust 控制器驱动，`client/src/` 0 份仿制 GDScript）
docs/           按主题组织的技术文档（索引见 docs/INDEX.md，未决冲突见 docs/CONFLICTS.md）
docs/guide/     面向攻略作者的游戏机制行为手册
recovered-src/  从正版 .pck 回收的原始文本脚本与场景（164 个文件）
rsc/            本地解包产物（gitignore，由 tools/pck_extract.py 生成）
```

## 文档导航

- 全部技术文档总索引：[docs/INDEX.md](docs/INDEX.md)
- 当前状态与缺口总览：[docs/00-status.md](docs/00-status.md)
- 不可解决的冲突汇总表：[docs/CONFLICTS.md](docs/CONFLICTS.md)
- 协作者接手与开发备忘：[docs/HANDOVER.md](docs/HANDOVER.md)
- 攻略向游戏行为手册：[docs/guide/README.md](docs/guide/README.md)

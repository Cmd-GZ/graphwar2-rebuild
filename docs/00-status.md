# 00 · 当前状态总览

> 本页是**唯一权威**的状态页。历史与已推翻的结论在 `archive/`，只作过程档案。

## 0. 诚实声明（先读这条）

1. **本目录只放长期有效的知识**，不放"本轮做了什么"。提交历史用 `git log` 看；
   `docs/archive/` 里是已被吸收的旧文，只为留证据轨迹与旧引用不失效。
2. **四档证据标记**（[`06-verification.md`](06-verification.md) §1）：
   **逐位验证**（与真二进制输出完全相等）/ **观测**（读到字节、伪代码、真帧）/ **推断**（写明缺什么）/
   **未知**（没有证据）。任何一条结论都必须能指到其中一档；合并文档时**标记原样搬运**。
3. **`client/` 是仿制品**：它照恢复出的 `.tscn` 与真机真帧重写，**不是原版源码**——
   原版的界面控制器是 Rust 模块，在 `.so` 里。所以"看起来对"**不是**复原证据。
4. **客户端自检条数是回归保护，不是复原证据。** 两个口径别混
   （**2026-11-26 在 master `778a312` 上实跑**：`@@SELFTEST_COVERAGE groups=33 checks=717 expected=717
   missing=0(claimed 0 / degraded 0 / silent 0)`、`SELFTEST **717 passed / 0 failed / 1 skipped**`。
   **四个前置**（缺一个就降级，全部是环境不是代码）：① `client/assets/` 齐；
   ② `cargo build --example serve_match`；③ 可写 `HOME`；④ 那份真回放在
   `$HOME/.local/share/godot/app_userdata/Graphwar/replays/`（`client/tools/selftest.gd` 只读它）。
   缺 ④ 时是 `654 / 0 / 3 skip`（`missing=63`，全部 degraded / silent 0）；缺 ① 时另有三档历史读数
   `591 / 667 / 618`（2026-11-07 当轮，**本轮未复测**）。命令与判据见 [`18-build.md`](18-build.md) §10.3.4）。
   **判据 = `missing=0` 且 `silent=0`，不是 `passed` 数。**
   整局逐位的旧口径是 **71/400 帧完全一致**（[`06-verification.md`](06-verification.md) §21，**当轮**读数）；
   现行的三根驱动轴见 §0.4 顶部那张表。

## 1. 一句话状态

## 0.1b 「离完成还差多少」—— **四个维度分开看**（2026-11-08 晚，第八~十轮合并后）

> ⚠️ `527/527` 是**模块级**口径（每个模块都有文件+档位），**不是**函数级复原率
> （函数级 **A `313/527 = 59.4 %`（含 na）／**B `313/438 = 71.5 %`**（剔 na，**招牌数**）／B′ `313/445 = 70.3 %`**，§0.4）。
> 只用 §0.2 那一个数会被误读成"做完了"。下面四个维度的**分母完全不同**，
> 混着说必然虚报。数字都能复跑，命令见 `AGENTS.md`「合并纪律 B」。

| 维度 | 现状 | 分母 | 还差什么 | 可做性 |
|---|---|---|---|---|
| **① 函数身份** | **527 / 13,263 有 `panic::Location` 归属（4.0%）**；**但"12,736 个没有任何符号表能定名"这句已被 2026-11-27 的证据推翻**：Android 2.0.60 的 `.so` **`.symtab` 未剥离**（18,793 个 FUNC 符号、12,609 条 `.text` 函数有真名）⇒ 可用「FDE 尺寸 + 指令指纹 + 结构/导入符号」做**同源跨构建匹配**定名。已实测：527 内 179 条无名里定到 **52 条**（`docs/06` §136）；13,263 条的分类也用上了它（§134）。**尚未做的是把 Android 名字全量映射到 Linux 地址**（当前只有 527 内的映射）。结构指纹仍是 12,736 那批的**候选**手段（预注册 top-1 76.4%）。|
| **② 名字** | **348 / 527 有原版真名（66%）** | 可归属函数 | 179 个无名：138 个给出推断、**41 个只能标未知**（其中 39 个在 Windows 侧本身也没名字） | 基本到顶 |
| **③ 行为一致** | **647 / 1080 批逐位相同（59.9%）** | 401 份快照的结算批（`fire` 轴 + `--policy default`） | 433 批失败按**归因确定度**分四档：**A 211**（值级互斥，已证与我方无关）· **B 210**（机制已定位、修法未验证：`end_x`/`pos_x` 两次读 205 + 死效块 5）· **C 12**（仍在三条开放线上：含 NaN 11 + 常数不符 1）· **D 0** | 可及上限 **775 / 1080**（悲观）· **869 / 1080**（乐观）；**211 批**已证与我方无关 ⇒ 天花板 **869**（还剩 **222 批**可争），**不是**"就在附近" |
| **④ 客户端** | 视图层已换 24 个原版脚本；**控制器仍是 GDScript 仿制** | 原版 Rust 控制器 | 控制器要迁回 Rust（`AGENTS.md` §0.4）；两个输入端（`pos_info_event` / graphics 51·53·55）已换真链路 | **最大的一块欠账** |

### 0.1b.1 ③「行为一致」那一行的三个界怎么来的（2026-11-09 实测）

> 口径：**`fire` 轴 + `--policy default`**（本快照上它与 `batch` 轴逐字节相同）。三条界都是
> 实测分档算出来的，不是估计；**不同轴的数不许放一起比**（`AGENTS.md`「合并纪律 C」）。

- **分档判据**（互斥、可加总：`433 = 211 + 210 + 12 + 0`）：
  **A** = 批内有「值级互斥」——回放**自己记的那个点**，用回放**自己记的** `corrected_function`
  （Normal 走 `y = f(x)`）或用我方逐位验证过的 RK4（DiffEq）**复算不出同一个 `y`**，
  且 `pos_x == end_x`（先把"两份数组"这条解释排除掉）；
  **B** = 没有值级互斥，但 `pos_x ≠ end_x`（`docs/06` §28：这两个字段是**两个装配点、两个时刻**的两次读），
  或死效块结构差（D 桶）；**C** = A/B 都不命中、落在三条开放线上；**D** = 以上都不是（实测 **0**）。
- **硬上界 = 1080 − 211 = 869**。A 档那一对 `pos_x`/`pos_y` 是回放**同时刻的一次 16 字节拷贝**
  （`docs/06` §37），`y ≠ f(x)` ⇒ 任何忠实实现都产不出这个点。背书两处：`docs/06` §33.3 的
  unicorn 单发复核；本次抽 60 发用真二进制求值器（`docs/06` §25.2 ④）——正对照 30 发 **30/30** 命中，
  407 里 28 发 **我方 28/28 与真二进制逐位相同**、其中 **18 发真二进制复现不出回放的 `pos_y`**。
  ⇒ A 档**永远不可能命中**，这就是天花板。
- **乐观界 = 647 + 210 + 12 = 869**：B、C 两档全中。它与硬上界**重合不是巧合**——D = 0，
  意思是"三条开放线之外没有别的批"。
- **保守界 = 647 + 128 = 775**：只数 B 档里 diff **全部**落在该机制负责字段上的批
  （`end_x`/`pos_x` 123 批 + 死效块 5 批）；B 档另有 82 批还带 `pos_y` 差，这套修法不负责，**不计入**。
  ⚠️ 这是"**若**修法成立"的上限、不是保证：`docs/06` §28 在 12 发新样本里**没复现出**两字段不等，
  触发条件仍未知。
- **旧说法更正（就地改，理由留档）**：本行原写"407 批已确认是回放自身不自洽 ⇒ 上限就在附近"。
  407 是 `docs/06` §25 的判决、经第三方 `docs/158` 独立复现，判决本身站得住；**但 `docs/06` §28 更晚**：
  `end_x` 与 `pos_x` 来自两个不同对象、两个时刻 ⇒ 只被"两字段不等"覆盖的 **145 批是机制、不是矛盾**，
  降为 B；`pos_x == end_x` 的那 262 批里又有 **189 批**只是末位差（1 ulp 级），
  正是 `docs/HANDOVER.md` §0.0.0.2f 里 66 号线（token 常数 +1 ulp）的靶子。
  另：旧文明细 "C 14 / E2 11 / D 5" 实测是 **C 14 / E2 7 / D 5**（合计仍是 26）。
- **条件上界**：若 66 号线成立（真二进制用的 token 常数确实 +1 ulp），A 里 Normal 侧那 **65 批**
  末位差要移进 C ⇒ A = 146、天花板 **934**；DiffEq 侧 129 批不受该线影响
  （`docs/06` §36：DiffEq 局 `corrected_function == function`，**没有常数**）。

复跑（在 `gw2-rebuild/` 根下；产物 `fire.jsonl` / `fold.jsonl` 留在同一目录）：

```bash
export CARGO_HOME=<WS>/.cargo-home CARGO_TARGET_DIR=<私有 target>
R=<401 份快照目录>
cargo run --release --offline -q --example replay_attrib -- --dir $R --drive fire --policy default --json fire.jsonl
cargo run --release --offline -q --example residual_fold  -- --dir $R --json fold.jsonl
python3 tools/bit_exact_attrib.py --json fire.jsonl --check-baseline --axis fire        # 桶表；护栏 7 项全一致
python3 tools/residual_fold.py --fold fold.jsonl --attrib fire.jsonl --table table.tsv  # 407 = 262 ∪ 218；正对照 647 批 0 误报
python3 - <<'PY'   # A/B/C 分档（判据见上；D 为 0）
import importlib.util as u
def mod(n, p):
    s = u.spec_from_file_location(n, p); m = u.module_from_spec(s); s.loader.exec_module(m); return m
B = mod("b", "tools/bit_exact_attrib.py"); F = mod("r", "tools/residual_fold.py")
fold = {}
for x in F.load_jsonl("fold.jsonl"): fold.setdefault((x["file"], x["batch"]), []).append(x)
n = {"A": 0, "B": 0, "C": 0}
for r in B.load("fire.jsonl"):
    if r["content_ok"]: continue
    ss = fold[(r["file"], r["batch"])]
    A = any((x["mode"] == "Normal" and x["pos_eq_endx"] and x["split_ok"] and x["has_expl"]
             and not F.pos_is_start(x) and not isinstance(x["pos_y"], str) and not x["self_hit"])
            or (x["mode"] == "DiffEq" and x["ode_found"] and not x["ode_hit"]) for x in ss)
    k = "A" if A else "B" if (B.classify(r)[0] == "D" or any(not x["pos_eq_endx"] for x in ss)) else "C"
    n[k] += 1
print(n)   # {'A': 211, 'B': 210, 'C': 12}
PY
```

#### 0.1b.2 **源代码还原**这条线还差什么（按"**缺口性质**"分类，2026-11-09）

> 上面那张表按**维度**看进度；这张表按**缺口性质**看。分类的目的是回答一个具体问题：
> **"这条能不能靠干活推上去"** —— 而不是把"没干"和"干不成"混在一起说。
>
> 分档依据见 `AGENTS.md` §1b：**主证据**=二进制；**观测证据**=真实报文/回放/真机；
> **线索**=玩家说法（只能指方向，不算证据）。

| 性质 | 含义 | 卡在哪一步 |
|---|---|---|
| **Ａ 缺工程** | 证据齐了，只差写 | 时间/工作量 |
| **Ｂ 缺样本（易得）** | 需要"某一局真的发生过"，而**会玩的人几分钟就能造** | 找人打一局 |
| **Ｃ 缺样本（难造）** | 需要搭环境 / hook / 特定版本才能造出来 | 工程 + 运气 |
| **Ｄ 缺真值（可运行时挖）** | 二进制里有代码，但"这次走哪条 / 多久一次"要看现场 | 开游戏 + frida |
| **Ｅ 物理不可得** | 客户端二进制里**根本没有**，挖到底也没有 | 不可做 |

| 缺口 | 具体是什么 | 性质 | 现状 / 下一步 |
|---|---|---|---|
| **客户端控制器** | `client/src/screens/*.gd` 仍有 **6,062 行**仿制品；67 号把弹道生命周期/回合超时/AI 闸门搬进 Rust（`play_screen.gd` 只降 12 行） | **Ａ 缺工程** | ✅ 可做，量大；继续按 67 号的路子切 |
| **客户端像素保真** | 视觉对拍已有真值（`docs/06` §53–§58、§120）：主菜单 **0 像素**；`replay_lobby` **0 像素**（§56）；`campaign` / `level_popup` **L2 0 块**、残差 0.1718 % / 0.1008 %（全部是**文字栅格化**，§120.5）；`replay_play` / `replay_end` **856 px = 0.0384 %、L2 0、三轮逐 px 相同**（§120，按 tick 停帧后）。⚠️ **采集前置：停帧按 tick 预注册**（`fixtures/frame_capture_freeze_plan.txt`），否则 `replay_play`/`replay_end` 读数会在 856 / 1126 px 之间跳（差 270 px = 我方回放屏多画的闪烁光标） | **Ａ 缺工程** | ✅ 2026-11-26 一轮：三屏归零 + 抓到并修掉一个**源码级**复原错误（`update_sprite` 的 `scale.x` 漏 `k`，§58）。§120 把"停帧时机"钉成预注册值（按 tick），此后两屏读数可复现 |
| **1 个 manager 仍是 `assembled`** | 只构造注册、没接事件流（**19 wired / 2 layout / 1 assembled / 0 stub = 22**）。已升档：Rank/Name/LocalPlayer（74）+ Color/Soldier/Graphics/FHR（77）+ LocalPlayer 五道门（79）；余 1 格见 [`docs/161`](161-manager-gaps.md) | **Ａ 缺工程** | ✅ 可做；GSM 卡 `src/game.rs` 禁区，**别派** |
| ~~收敛层 `diffconv` 未跟 S3~~ | 内核按到达序逐发挖洞了，收敛层也跟上了（`batch_conv` 内容 **637 / 1080**、种类 **1075 / 1080**，逐批对照"变好 128 / 变差 0"） | **Ａ → 已结案** | ✅ `docs/06` §34c（73 号） |
| ~~`ShotLifecycle` 文件归属~~ | 原版在 `game_state_manager`，我方原来落在 `play_screen_control` | **Ａ → 已结案（2026-11-26）** | ✅ 按 `Location` 证据（`0x470840` / `0x472470` 都指 `graphwar_game_state_manager.rs`）整体搬过去；1762/0 不变 |
| ~~弹道"打不全就复原"~~ | 原以为要"部分命中"的样本（语料 397 份里 0 份） | **Ｂ 缺样本（易得）→ 已结案** | ✅ **用户打了两炮就拿到**（`docs/06` §34b）：部分命中 ⇒ 回合末整组 `alive:true`；全清 ⇒ 不复原 |
| Level 18–20 / `flip=1` 样本 | 多士兵 / Bot / 翻转 | **Ｂ 缺样本（易得）→ 已补** | ✅ 49 号已抓（`docs/06` §31） |
| ~~**1 ulp 的正主**~~ | 只出现在 **AI 开的那一发**；人类开火抓不到 | **Ｃ → 停做（四条路都没复现）** | ✅ LAN+AI 局造出来了（`docs/06` §42）、AI-vs-AI 收敛解 6 发三样同抓 0 ulp（§45）、`y0` 是"抄两遍"（§47）⇒ **打印级判据结构性没有判别力**，别再立项（**这不等于证明它不存在**，只是没有可判它的观测） |
| ~~`drive_frame` 接线~~ | 真缺的是**节奏真值**（调用次数/顺序），不是画面 | **Ｄ → 已量到 + 决定不接** | ✅ 节奏 = 60.00 tick/s、泵只跟 tick 走、`delta` 从不被读（`docs/06` §44）；接不接的判据与触发条件在 §49（85 号）：**改的是读数、不是画面** |
| libm 的真值 | 我们靠 unicorn 复算，那是模拟 | **Ｄ** | 已用"闭环对照真硬件指令"识别过两处（52 号：`pow` 与 NaN 符号位），剩下的边界需真机 |
| 联机 / 回放驱动 / 关卡坐标 | 部分是我们自定 | **Ｄ + Ｅ 混合** | 客户端侧代码可读（Ｄ）；**服务端撮合在客户端二进制里没有**（Ｅ） |
| **12,736 个无 `Location` 函数** | 只能到"结构同源候选"（**76.4%（预注册 `scal=0.25`）/ 78.2%（并列桶最高）**，CI [72.12, 84.24]）；角色推断 40.5% < 平凡基线 44.3% | **Ｅ 信息天花板** | 到顶；再往上要换证据来源，不是调权重 |
| 美术的**源文件**（`.svg`/`.ttf`） | 包里只有产物（167 `.ctex` + 7 `.fontdata`） | **Ｅ 物理不可得** | 不可做；**但图能用**（`.ctex` 内部就是 WebP） |

**这张表的用法**：先看"性质"再看"现状"。
- 标 **Ｂ** 的，**别派 agent**，去找会玩的人打一局（成本几分钟）；
- 标 **Ｃ** 的，先评估"搭环境要多久"，再决定值不值；
- 标 **Ｄ** 的，开游戏 + hook，不要指望静态读完；
- 标 **Ｅ** 的，**别立项**（历史上"服务端逻辑"和"`.svg` 源"都属这类）。

**另外两个不要忘的口径**：

- **平台**：Linux 已验；Windows/Android 可构建；**macOS 未验**（没有环境）。
- **资产**：要分清两件事 —— **图能用**（`.ctex` 内部就是 **WebP**，实测首字节 `GST2…RIFF…WEBP`，
  我们的 `client/assets/` 已放 **142 个 `.ctex`** 并在跑，见 [`16`](16-client.md) §44 的 texture-loader）；
  **源拿不回**（`res://…svg` / `.ttf` 是 Godot 导入时的**源**，导出后只剩产物，光栅化不可逆）。
  ⇒ 只有"想要 SVG 源文件"时才需要描摹；**展示/绘制用直接解码 `.ctex` 即可**。

## 0.2 进度尺（2026-11-07 深夜，**这才是"还原了多少"**）

> 口径：**原版可归属函数里，我们还原并验证了多少**。不用测试条数当进度（见 `AGENTS.md` §0.2）。
> 复现：`python3 tools/coverage_matrix.py`（`--check` 只校验不重写）。

```
原版可归属函数 527 个，分布在 82 个模块（66 个 scope=graphwar 占 431、16 个 scope=other 的模块占 96）
   **模块分母 2026-11-28 从 78 修正为 82**（T112）：旧清单按 panic::Location 建 ⇒ Linux .so 里
   `src/<模块>.rs` 字面量 0 次的模块连行都不会有（实测 11 个）。补的 4 处 = 3 个整模块缺行
   + 1 个 scope 记错；其中 graphwar_ban_list / graphwar_version **早已实现**（观测），真正未做的是
   graphwar_id_maker / time_probe 两个 ⇒ **模块级 80/82 = 97.6 %**（旧读数 100 % 里白送了两个模块）。
   依据 docs/06 §157、fixtures/module_denom_plan.txt、fixtures/module_denom_audit.tsv。
   **模块级**：已归属 527（每个函数所属模块都有我方文件+档位；逐位 89 / 观测 438 / 推断 0 是模块档位的加权）｜
    **函数级（2026-11-27 收尾实测，`tools/function_coverage.py --stats`）**：**A `313/527 = 59.4 %`**（含 na）
       ／ **B `313/438 = 71.5 %`**（剔 na `na:*`，**招牌数**）／ B′ `313/445 = 70.3 %`。F 档 F1 313 / F2 71 / F3 143。
       ／ B′ `279/446 = 62.6 %`（只剔强 na）；**A/B 必须同时报**（T82 §129 的 153 条 F3 里 88 条不该我们手写）
       （2026-11-26：`polish_notation_converter` 的 `0x4f5450` 对拍 18/18 逐位 ⇒ 88→89；
        439 里**本质可隔离执行的只有 129（29.4%）**，其余 310 要 Godot/分配器/线程 ⇒ 观测分母的可及上限，`docs/06` §64）
归属率 527 / 13263 个 Ghidra 函数 = 4.0%（硬上限：纯计算函数没有 panic 就没有锚）
```

> **2026-11-07 夜更正**：这段长期写着 `已实现 281（逐位 98 / 观测 183）｜ 未做 161 ｜ 完全未知模块 22`，
> 与 `docs/coverage-matrix.tsv` 实测**不符**（该表 77 个模块行全部是 `观测`/`逐位`，`未做` 为 0）。
> 分子 281 是 2026-11-06 21:27 那一版的值、此后再未更新（分母 527 在 `ea287fc` 已改对，分子没跟上）。
> 现按 `python3 tools/coverage_matrix.py` 重算结果更正，与 `--check` 一致。

⚠️ **527 是可度量下限，不是模块规模**——求值器 `0x4eb9d0`、采样器 `0x3c2530` 全函数体零 Location 引用。

### 0.2.1 分母在 2026-11-07 深夜被**改大**过（不是进度倒退）

旧的 `488 / 70 个模块` 是错的，两个原因，都来自 2024 版未 strip 的符号表（`docs/02` §18）：

1. **漏记 7 个 crate 内模块**：`backtracer` / `function_token` / `graphwar_event_queue` /
   `graphwar_game_info` / `graphwar_player_config`(8 函数) / `graphwar_replay_reader` / `graphwar_stream_buffer`；
2. **`weak_caller` 分类错误**：旧文档判它是"第三方依赖、不计入总账"，
   但符号表里有 `graphwarrust::weak_caller` 的 27 个 direct 符号 ⇒ 它是 **crate 内模块**，
   那 39 个可归属函数应当计入 ⇒ 分母 +39。

⇒ `527/527` 是当前口径（改分母那次之后，分子在 2026-11-06 深夜也补齐了）；
更早的 `281/488 = 57.6%`、`281/527 = 53.3%` 都已作废——它们统计的是同一份代码的**半成品状态**。

## 0.3 本轮（2026-11-07 夜，8 份任务书）新增

| # | 分支 | 产出 | 档位 |
|---|---|---|---|
| 01 | `agent/assemble-min` | `_scaffold/root_wiring.rs`：`GraphwarModuleContainer` 装载器（`TypeId`→`Rc<RefCell<M>>`）+ **真装配 3 个 manager**；Setup/Game 两屏、Game 屏挂 Plane + EntityDrawer + 3 假实体 | 观测（86 条 headless 断言） |
| 02 | `agent/function-drawer-node` | `FunctionDrawer` 成真节点；`update_function` **增量追加**（132 条断言）；顺带更正 §32 的 map value 形状（40 B 三元组）与宽度常量 `0.125`（`.rodata 0x1baff8` 逐位） | 观测 + 逐位（常量） |
| 03 | `agent/bit-exact-report` | 整局对拍剩余失败**归因表**（401 份回放，失败 512 批全部落桶）：爆炸点 y 末位差 170 / 多发批结构 123 / end_x 差一点 95 / …；**否证** "A 类熵是主因"（0 批） | 观测（`--check-baseline` 7 个数全一致） |
| 04 | `agent/campaign-data` | 21 关参数表落进 `graphwar_campaign_control::LEVEL_INFO`，客户端 PLACEHOLDER 清零（13 条测试，21×7 逐字段） | 观测（数字与 118 §7.1 逐行相同） |
| 05 | `agent/crossbuild` | Win x86_64 / Android arm64 **check+build 都成立**（便携 llvm-mingw + NDK）；修 2 处"编得过但静默做错事"（`/dev/urandom`、`$HOME` 拼路径） | 观测（wine 入口探针 PASS） |
| 06 | `agent/name-match-review` | 唯一匹配 733 → 762；多候选 63 → 37；444 无候选归因（`icf 0 / tiny 172 / other 266 / inlined 6`）；修掉"夹具无法复现" | 观测 + 推断（每条带 `arbi=`） |
| 07 | `agent/docs-renumber` | `docs/16` 编号 1..40 连续（242 处标题）、318 处交叉引用、`tools/check_doc_refs.py` 退出码 0 | 观测（脚本可重跑） |
| 08 | `agent/viewport` | 105 个原版 `.gd` 清点：**40 可直接换 / 5 等装配 / 60 不能换**（52 游戏 + 53 插件）；最小试验 57 断言 | 观测（headless 实测） |

## 0.4 下一轮最高性价比（按"能不能指到证据"排）

> **现行值（2026-11-08 凌晨实测；唯一权威数字源 = `fixtures/guardrails.json`）**：
>
> | 指标 | `fire` | `batch` | `batch_conv` |
> |---|---|---|---|
> | 内容命中 | **647 / 1080** | **647 / 1080** | **633 / 1080** |
> | 种类序列 | **1075 / 1080** | **1075 / 1080** | **1075 / 1080** |
>
> 延迟段（`batch` 轴）：死亡集合 **366 / 385**（漏报 0）、挖洞点 **207 / 294**。
> 复跑：`README.md`「对拍现在多准」那三条命令（`replay_attrib --drive fire|batch --policy default`、
> `batch_conv --policy strict`）。
> ⚠️ **分母是 1080 批**（`guardrails.json` 的 `batches`；`replay_attrib` 里 `batches_total` 逐批 +1，
> `content_ok` / `kind_seq_ok` 也是逐批计）。交接稿里 `647/1075` 这种连写是
> **"内容 647、种类序列 1075"两项并列**，不是分数——**别当成分母 1075**。
> **审计 2026-11-08**：本节原表是 2026-11-07 深夜的**当轮**读数
> （内容 325 / 346 / 595、种类序列 819 / 919 / 1074、死亡 215/379、挖洞 140/262），已按现行值替换；
> 那一轮的数保留在 `archive/155-round-log.md` §24–§29、§39–§41（当轮日志，不删）。
> ⚠️ 下面第 1、3 条的归因数出自 `archive/155-round-log.md` §24 的**当轮**读数（`conv` 轴，那时内容命中 568/1080
> ⇒ 失败 512 批）；**现行 `batch_conv` 内容命中 633 ⇒ 失败 447 批**，百分比要按现行分母重算。

> ⚠️ **这次审计改了什么**（2026-11-08，详见 [`154-docs-audit.md`](154-docs-audit.md)）：
> ① 本页 §0 的自检条数 694 → **709**；② §0.2.1 的"327 个真名" → **348**
> （`archive/157-name-matching.md` §37–§40 的三表并集口径）；③ §0.4 三轴表按 `guardrails.json` 换新，并把
> 口径写清（`647 / 1075` 连写 = 内容 647 **与** 种类序列 1075 两项并列，分母都是 1080 批）；
> ④ §2「协议」行 73/73 + 72 → **74/74 + 74**（`docs/07` §5.1/§6）；
> ⑤ §2/§3/§4 里 10 条指错文档的链接（标签是 `16`/`12`/`15`，目标却成 `06`/`13`/`05`）已改回。

1. **爆炸点 y 的末位差**（`archive/155-round-log.md` §24 当轮：170 批，占该轴失败 33.2%）——三个假设已被数据否掉，
   机制仍**未知**（`archive/155-round-log.md` §25/§26），不是"改个常量"就能修；
2. ~~**多发批结构接线（123 批）**~~ **✅ 已完成**：`docs/141` 的分组已接进驱动与收敛层
   （原记"预计 818 → 918"）；**当轮**复算 `batch` 种类序列 **919/1080**、`batch_conv` **1074/1080**
   ⇒ **现行两条轴都是 1075/1080**（审计 2026-11-08，见上表）；
3. **挖洞点轴**（`archive/155-round-log.md` §24 当轮：延迟段 271 批里 200 例我方点在该回放的任何 `DestroyObstacle` 里都不存在；
   **现行分母是 294、命中 207**，2026-11-08 审计按 `guardrails.json` 更正，原记"262"是当轮值）——机制**未知**，先定性；
4. ~~**`EffectInfo`(tag44) 的生产者**——全 `.text` 只有 2 处 `movabs` 且都是消费者，需换路子找（调用点/槽）~~
   **✅ 已结案**：换的是"判别值 store"那条路 —— 2 个生产者在 `0x472470` 体内（`0x4729be`/`0x472e35`，
   后者是形态① 的 `movabs i64::MAX`+`add rax,0x2d`），另有 2 个消费者（`0x4bf09b`/`0x4e2dd4`），
   见 `docs/07` §10 与 `docs/06` §37。原记的"裸 `movabs 0x8000…2c` 只有 2 处且都是消费者"这一读数
   **仍成立**（任务 83 四形态复扫复核：tag 44 共 **4 处**，地址不变）；
5. 剩余 19 个 manager 的装配，与 `PlayScreenControl` 节点化（01 只做了 3 个 + 替代形状）。

## 0.5 源码目录约定（2026-11 起，**看代码前先读这条**）

`src/` 的文件名现在**就是原版模块名**，所以读代码不用再猜对应关系：

* `src/graphwar_*.rs` = 58 个原版 `graphwar_*.rs` 之一（如 `graphwar_turn_manager.rs`）；
  一个原版文件被我方拆成两份时，主文件用原版名、第二份进同名目录
  （`graphwar_shot_calculator/settle.rs`、`graphwar_level_generator/tables.rs`、
  `math_function/to_text.rs`）；
* `src/entity_drawer.rs` = 12 个非 `graphwar_` 游戏模块之一；
* `src/events.rs` / `game.rs` / `plane.rs` / `server.rs` / `turnstate.rs` = **混装**了多个原版模块、
  边界尚未证实，按 `AGENTS.md` 铁律 2 原地保留并登记在待拆表里；
* `src/_scaffold/` = **我方自造**的桥接/工具（GDExtension 入口、C ABI、报文装配、对拍器、
  ChaCha12、gzip、broker 服务端）——原版没有这些东西，目录里有 `README.md` 逐条说明。

完整对照表（82 个模块逐行 + 状态 + 依据）见 [`02-module-map.md`](02-module-map.md) §17；
**模块的权威清单（78 模块 / 165 类型 / 290 方法名）**见同文件 §18；
**527 个可归属函数里 348 个有原版真名**（并集 351 个地址，其中 6 个不在 527 内；无名 179 个
= 138 推断 + 41 未知）——名字 ↔ x86 地址见 `fixtures/name_to_addr.tsv`（§20 是**当轮**的
327 条单表口径，现行口径见 `archive/157-name-matching.md` §37–§40 的三表并集）。


内核（函数语言 / 弹道 / 掩膜 / 命中 / 协议 / broker / 回合与生命 / 服务端 / 关卡 / 战役数据 / AI 参数）
已复原到"逐位验证"或"强观测"；`client/` 里 **15/15 界面**能启动、能开一局（⚠️ 其中 **8 份是原版 `.tscn`**、7 份仍是 12 行存根 + `.gd::build()` 手搭树；「能启动」是行为口径，不是源码级复原口径），弹道与命中走内核，
并且**回放播放器、联机层、音频播放层、`token → 文本` 都已经接上了**。
仍做不到的是 [`06-verification.md`](06-verification.md) §17 那几项**被证明做不到**的逐位一致
（两类非确定性、墙钟、渲染管线）。

## 2. 已完成（可执行 + 有验收）

| 部件 | 代码 | 验收 | 文档 |
|---|---|---|---|
| 函数文法 / 求值 / token→文本 | `src/math_function.rs`（+ `src/math_function/to_text.rs`） | 90 例文法 + 37/70 条真值夹具；`to_text` 1032/1032 | [`03`](03-function-language.md) |
| 等弦长采点（含 RK4） | `src/graphwar_path_calculator.rs` | 224 条真值夹具 + **oracle 24/24 逐点逐位相等** | [`04`](04-path-sampling.md) §9 |
| 修正常数 + 开火原语 | `src/graphwar_shot_calculator.rs` | 端到端冒烟 + 上游 648 例对拍 + 装配校验 15 组 | [`05`](05-shot-pipeline.md) |
| 坐标 / 掩膜 / 光栅化 | `src/plane.rs` | 与真二进制**逐字节 / 300 随机点**一致；摧毁 = 挖 `r=0.5` 洞 | [`08`](08-plane.md) §10 |
| 弹道与命中结算 | `src/graphwar_shot_calculator/settle.rs` | 整关回放致死集合逐发一致；实况 0.01 下 82 发并集 **152/152** | [`14`](14-turn.md) §6 |
| 命中判定暴露给引擎 | `src/_scaffold/api.rs` | `hit_test` 与 `resolve` **同一个函数体**（无第二份实现） | [`16`](16-client.md) §4 |
| 事件 / 生命 / 回合状态机 | `src/events.rs`、`src/graphwar_life_manager.rs`、`src/turnstate.rs` | 6 状态 7 事件，**13 次迁移逐个相同** | [`14`](14-turn.md) §2 |
| 协议 + 编解码 | `src/_scaffold/protocol.rs` | **74/74 事件全字段**；判别值 **74 条**（72 条来自 `cmp` 相等测试链 + `63`/`65` 由 arm64 跳转表定死） | [`07`](07-protocol.md) §5.1、§6–§7 |
| broker（房间列表） | `src/_scaffold/broker.rs` | 12 条测试；`VersionInfo` → `GameInfo` 线格式与真实抓包一致 | [`09`](09-network.md) §6 |
| 服务端（握手 / Match / 一回合 / 整局循环） | `src/server.rs`、`src/game.rs`、`src/graphwar_game_server.rs` | 与抓包逐字节/逐条一致；真实 TCP 跑到 `EndingGame` | [`09`](09-network.md) §3–§5 |
| tick 时钟 | `src/graphwar_tick_handler.rs` | 113 个真实样本；`TickReply` 逐字节一致 | [`14`](14-turn.md) §1 |
| 关卡生成 | `src/graphwar_level_generator.rs` | 散布模式**逐位复现 13/13**；中心模式 4 个真值样本 | [`11`](11-levelgen.md) |
| 战役 21 关数据 | 数据在二进制；全表见 [`10`](10-campaign.md) §4 | 21/21 标题、21/21 描述、每关参数；**385 份回放交叉验证 21/21** | [`10`](10-campaign.md) |
| AI（进化） | `src/graphwar_function_evolutionator.rs` | **参数层 `逐位` 71/71**（`.rodata`/立即数逐项对表）；**抽样层与生成/装配层 `逐位`**——注入同一 ChaCha key 后**27 行逐 token 与真二进制相同**（C3 闭合，`fixtures/ai_gen_parity.tsv`）；**终止 = 25 s 墙钟**（`clock_gettime`/`CLOCK_MONOTONIC` + `cmp 25s`，动态注入 6/6 判死）；**未复原**：子代工厂三路选择（交叉后不再变异）——指令在但数据流读不通，硬搬会让两条 TCP 用例变红，已回退并登记；`hits` 项二进制是**带符号**（异队 +1/同队 −1），我方数 `killed.len()` 恒正（未修，需动 `game.rs`） | [`13`](13-ai.md) §26、[`06`](06-verification.md) §78 |
| GDExtension 入口与构建 | `src/_scaffold/gdext.rs` | 真 Godot 4.7.2 里注册成功；`.pck` 能从包启动 | [`18`](18-build.md) |
| 客户端 15 界面 + 内核接缝 | `client/` | `bash client/run.sh selftest`（2026-11-26 实跑 **717 / 0 / 1 skip**，`missing=0 silent=0`；前置见 `18-build.md` §10.3.4）；弹道/命中/障碍都走内核 | [`16`](16-client.md) |

## 3. 明确未知 / 已证不可复现

| 缺口 | 状态 | 文档 |
|---|---|---|
| 回合出场顺序 / 开局那批广播的顺序 | **A 类**：来自 `HashMap` 迭代序（`getrandom(16)` 播种）。钉住熵后跨进程一致，连 ChaCha 种子一起钉则 **345/370 帧逐字节相同** | [`12`](12-rng.md) §7 |
| 25 s 墙钟截断 / 多客户端竞态 | **B 类**：本质不由输入决定，只能定退化口径 | [`06`](06-verification.md) §17 |
| 目标「打不全就全部复原」的**判定点** | **未知**：形状已钉住（只能翻 alive + 广播 `LifeInfo`；不重建实体、不恢复障碍洞），但哪一刻、什么条件没找到；397 份回放里 **0 次部分命中** | [`15`](15-target-life.md) §4 |
| ~~音效 ↔ 事件的映射~~ → **5 条 mp3 归属钉到指针级** | ✅ **2026-11-26 结案（T19，`观测`）**：`explosion`←`EffectInfo{Explosion}`、`squash`←`EffectInfo{Death}`、`spark`←`EffectInfo{Spark|Ash}`（兜底臂）、`pop`←`SoldierInfo`、`unpop`←`EntityRemoved`，音量 −15/−15/−15/0/−5 dB；`humm.wav` 走 generator 归 `FunctionActive`；`GameStateInfo{Setup}` **不出声**（只清队列）。资源身份只认**指针相等**（5 处逐对相等），我方 `audio_control` 那张表被运行期证实 | [`17`](17-resources.md) §7、[`06`](06-verification.md) §70 |
| ~~通视检查 `0x567530`~~ → **`calculate_paths`（已定名）** | `0x567530`(Ghidra) = `0x467530` = `GraphwarPathCalculator::calculate_paths`（9 个 Location 锚；旧文档的"通视检查"只是语义猜测）。**对局不用**：17 个直接调用点全部是关卡构造（`setup_level_N` ×16 + `generate_level` ×1），`game_state`/`shot_calculator`/`game_server`/`computer_player_manager`/`plane` 零调用；函数指针三条取址形态（RELATIVE 槽 / `lea` / `imm64`）全 0 命中。⇒ **弹道与命中不需要实现它** | [`08`](08-plane.md) §5.6–5.7 |
| ~~掩膜的持有者与生命周期~~ → **`GraphwarObstacleManager` 的 `self+0x18`** | ✅ **2026-11-26 结案**：`ArcInner`+`Mutex`（锁字 `+0x10`、数据 ptr `+0x20`、len **600000**），读/写/挖同一段 `lock cmpxchg`；**没有每帧重建**（整表建一次 `0x466c40`→`0x3f1e50`） | [`06`](06-verification.md) §65、[`08`](08-plane.md) §12 |
| 段位怎么算 | ✅ **2026-11-26 改判 E 档（服务端）**：`rank_manager` 4 函数**算术指令 = 0**（正对照 `Plane::draw` 有 div/mul）、写入点两处都在收包侧、`.rodata` 只有 22 条 `res://ranks/rank_0..21.svg`、档位名/阈值表 0 命中；**`RankInfo` 线上 2 字段**（2 vs 3 收敛） | [`02`](02-module-map.md) §15、[`06`](06-verification.md) §65 |
| ~~弹道用什么原语画~~ → **`Line2D` 子节点 + `add_point` 逐点追加** | ✅ **2026-11-26 结案**：`add_point` 字面量 `0x29f39f` → 包装 `0x8b7210` → GOT 槽 `0x9bbf98` → **唯一**引用 `0x498f6e` ∈ `FunctionDrawer::update_function`（`0x498c70`）；线宽 f32 **0.125**、joint=ROUND、每帧 `min(len,(tick−active_tick)×30)`。15 个 `draw_*` 名字整文件 0 命中 | [`06`](06-verification.md) §65、[`16`](16-client.md) §69 |
| 跨架构逐位一致（Windows/Android 内核） | **未验证**，不承诺 | [`19`](19-android.md) §6 |

## 4. 交付侧：离"可玩 / 可验收"还差什么

| # | 项 | 现状 | 文档 |
|---|---|---|---|
| 1 | 回放播放器 | ✅ 已实现（按 tick 推进 + 内核重算弹道）；**播放控件是自定的** | [`16`](16-client.md) §10 |
| 2 | 联机层 | ✅ 客户端能真的连服务器；**用的是我们自己的服务端**，界面层仍有本地分支 | [`16`](16-client.md) §11 |
| 3 | 音频播放 | ✅ 播放层通了（含 `humm` 的 generator 路径）；**事件映射仍是未知** | [`17`](17-resources.md) §4 |
| 4 | AI 产物上线 | ✅ `token → 文本`（`0x4ec160`，1032/1032）已接进服务端 | [`13`](13-ai.md) §22 |
| 5 | 战役数据 | ✅ 21 关真数据已接进界面 | [`10`](10-campaign.md) §11 |
| 6 | 界面保真 | **15 屏有真值**（`docs/06` §53–§101）。⚠️ **2026-11-26 更正：此前「八屏 0 px / 回放两屏归零」是假通过** —— `--flow replay` 不加 `--seed-replays` 时两侧都拍成空回放列表（亮像素 0.0 % vs 播种后 55.6 %），空 vs 空 = 「0 px」。**带 seed 的真实读数（2026-11-27 起 = 按 tick 停帧口径）**：`menu` **0.000 %**、`replay_lobby` **0.000 %**、**`replay_play` 856 px = 0.0384 %（L2 0 块，三轮逐 px 相同）**、**`replay_end` 856 px = 0.0384 %**、**`campaign` 0.172 %（L3，全部文字栅格化）**、**`level_popup` 0.101 %（L3，全部文字栅格化）**、`player_skins` **0.000 %**；**对局屏**（2026-11-28 T100 复测，停帧口径）`match_ready` **0.0949 %（2 112 px，L2 0 块）** / `match_play` **0.0696 %（1 550 px，L2 0 块）**；结算框面板区 0 px。**断线「对局拆场」态（2026-11-29 T116 首次有真值）跨侧差异 22 432 → 1 140 px（0.051 %，L2 0 块）** —— 两块主因（∨ 12 552 px 翻回启用 / 棋盘 3 px 黑框 8 669 px）均已归零，判据指到原版源码与指令（`06` §161）。⚠️ **采集前置：停帧按 tick 预注册**（`fixtures/frame_capture_freeze_plan.txt` + `frame_capture.py --stop-plan`，见 `docs/06` §120）—— 不按 tick 停帧时 `replay_play`/`replay_end` 会在 856 / 1126 px 之间跳（270 px 差 = 我方回放屏多画的闪烁光标），`match_ready` 会撞上我方进屏过渡态。**原版 `.tscn` 已装 16/16 份**（全部与 `recovered-src/` 逐字节相同）；`client/src/screens/*.gd` 手抄树累计删 ≈1 900 行。⚠️ 像素只是判据不是目标（`HANDOVER` §0.0） | [`06`](06-verification.md) §53–§101 |
| 7 | 目标「打不全就复原」 | 实现了，但标 **推断**（判定点未知） | [`10`](10-campaign.md) §9 |
| 8 | 两类非确定性 | A 类缺一份未捕获的熵、B 类只能退化口径 | [`06`](06-verification.md) §17 |

## 5. 文档地图（读这一屏就够）

| 想知道什么 | 看哪里 |
|---|---|
| 全部文档的索引 | [`INDEX.md`](INDEX.md) |
| 压缩上下文后怎么接着干 | [`HANDOVER.md`](HANDOVER.md) |
| 怎么证明复原是对的 / 四档定义 / 哪些做不到 | [`06-verification.md`](06-verification.md) |
| 一次射击从输入到死亡 | [`05`](05-shot-pipeline.md) §7 |
| 模块 ↔ 函数对照 | [`02-module-map.md`](02-module-map.md) |
| 文档怎么重组的（迁移表） | [`MIGRATION.md`](MIGRATION.md) |

## 6. 已知的方法学陷阱（都踩过）

1. 反编译里的 `_DAT_xxxx` 是 **Ghidra 地址**，读原始字节要减 `0x100000`。
2. 把**虚地址**当 Ghidra 地址传给工具会得到 `not_found`；REA 甚至会把非入口地址当**文件偏移**返回一个无关函数（[`03`](03-function-language.md) §12 有量化版）。
3. `decompile_all` 的文件头含 `Ghidra 12.1.4`，直接 grep 浮点常量会被 `12.1` 污染。
4. 用途要靠**调用关系**定，不能凭函数内部特征猜。
5. 上游 `funcstarts.pkl` 是坏的（见 [`02`](02-module-map.md) §12），用 `funcstarts_ghidra_va.pkl`。
6. **调用图会骗人**：Rust 大量用函数指针派发，直接调用为零**不代表**没被使用（[`06`](06-verification.md) §12）。
7. **先查权威常量表再写代码**：`step` 曾被硬编码成 `0.5`，4 轮分析作废（[`06`](06-verification.md) §22）。
8. **Godot 的 `.gdextension` 与新增脚本要 `--import` 一次**，否则"代码写对了但没加载"（[`16`](16-client.md) §3）。
9. **口述要先落到格式判据上**：音频那次"包里有文件损坏"的真凶是使用者自己重封装的文件（[`17`](17-resources.md) §3）。
10. **hook libc 只能看到走 libc 的调用**：Rust 的 `getrandom` crate 走 syscall 318（[`12`](12-rng.md) §9）。

# PR #1 审核意见（lead）

> 本文件是**审核记录**（与 `docs/AUDIT-2026-11-26-source-vs-behaviour.md` 同类），入 master 以便协作者与后来人查阅。
> 被审对象：GitHub PR #1（分支 `origin/pr/1`）。**该 PR 未被整包合并**；下表「可直接吸收」的部分另以分支方式落地。

审核时间 2026-11-30 · 被审对象 `origin/pr/1`（2 commits，267 文件，+84523/−3116，基于最新 master `7162747`）
审核方式：4 名独立审计员分面（src / tests / 证据与文档 / 客户端与打包）+ **lead 亲自复跑全部门槛**。
所有数字都是本机实跑，不是引用 PR 自述。

---

## 一、一句话结论

**方向是对的，取证水平是本仓库至今最高的一档；但它交付的不是"更接近原版源码"，而是"一个能跑的 Windows 客户端 + 局部源码级复原"，并且在三处记错了账。按 `AGENTS.md` 现阶段的合并纪律，现在不能合。**

---

## 二、必须承认的优点（这些是真的，不该被下面的问题盖掉）

1. **取证硬**：我另建工具把 PR 引用的 **205 条 Windows 地址全部核了一遍 —— 0 条编造**，全部落在原版 `graphwarrust-2.0.60.dll` 的具名函数上。抽样 25 条，21 条证据充分。
   能到**逐字节**的例子：`.rdata 0x14d4620` = f64 `1/600` 逐位、`0x15ae360` = 版本三元组 `2.4.1`、`0x14c846c` = f32 `0.55`、`0xc7400` 的 56 B 组构造。
2. **依赖不是自己加的，是原版自己的**：原版 DLL 的路径串里直接写着 `git/checkouts/minimp4.rs-…/` **`f528d5d`**（与 PR 的 rev 逐字相同）、`openh264-0.6.1`、`rand-0.8.5`+`rand_chacha-0.3.1`+`rand_core-0.6.4`。这解答了我的第一反应（"是不是为了做 MP4 才引入"）—— **不是**。
3. **真值不是自产的**：`tools/windows_*_probe.py` 真的在 `ctypes.CDLL(原 DLL)` 里跑函数，`digest != ORIGINAL_SHA256 → 拒跑`。审计员把 `windows_math_truth.tsv` 的 30 106 行**重跑了一遍，逐行同序同内容 MATCH**；`windows_execution_timing_truth.json` 的 `body_sha256` 本机复算 MATCH。
4. **它改对了我们已知的偏差**：tick 边界 `t1==1 → ==0` 这类改动，不是"改测试迁就实现" —— 审计员 objdump 了 `should_tick`：`cmp edx,0x3b9aca00; sete al` ⇒ 严格大于才算到期；而 master 自己的 `docs/06` §44.6 / §51.5 早就把它登记成"我方已知差异"、源码注释还写着"测试里是有意用它钉成确定值"。**PR 改的是那个有意留下的偏差。**
5. **断言没缩水**：`tests/*.rs` 的 assert **4040 → 4563（+523）**；`client/tools/*_check.gd` 的断言 **2230 → 2630（+400）**；**没有一个文件下降**；被删的 6 处真值断言**全部 1:1 换成更严的形式**（容差 `1.0 → 1e-9`）。**没有把任何既有断言降级成 warn/print/if。**
6. **行为护栏反而变好了**：我实跑三轴 —— `fire` 647、`batch` 647 **与基线完全一致**；**`batch_conv` 内容命中 637 → 647（+10）**。

---

## 三、违反本项目标准的地方（这是重点，也是用户要我特别审的）

### 3.1 项目目标是"源码级还原"，而这一轮的主交付是"能跑的产品"

`AGENTS.md` §0 原话：**"最终目标：还原出这款游戏的源代码。不是造一个能玩的替代品…构建出一个行为一致的二进制只是第一步"**。

这份 PR 的体量与叙事重心都指向后者：
- **+48 863 行新增 `src/` 里约 65% 是 `_scaffold`（产品代码），按口径 0 行进 527 分母**；
- 两个 commit 的标题是 `deliver runnable source client and offline build workflow`、`restore … lifecycle`；
- 新增打包/分发层：`tools/package_open.py`（造独立可分发目录）、`tools/run_client.py`、`docs/WINDOWS-OPEN-STATUS.md`、`licenses/*`、DLL SHA256 收据；
- commit 的 `Validation:` 首行是 **1991/0/2**、**2179/0/2** —— **测试条数领衔**，而 §0.2 明确"进度按原版的分母算，不按我们自己的测试条数算"。

**判断：不是"完全没理解"，而是"理解了一半"** —— 地址级取证确实在奔源码级还原；但**把"能跑通 + 自测全绿"当成阶段成果来交付**，并把度量叙事换成了它。

### 3.2 README：两句最重的诚实陈述被删掉，而不是搬走

| master | PR |
|---|---|
| 「`client/` 的流程…**是推断出来的，不是从原版读出来的**」 | **整句删除**（在 README 与 OPEN-STATUS 里都找不到等价量级表述） |
| 「**这是当前最大的一块不诚实**，也是下一步要迁回 Rust 的原因」 | **整句删除** |
| 「三条驱动轴没有一条到 100%——最严内容命中最高 **595/1080**」 | 「没有一条达到全量命中…具体历史读数见下文」（**数字删了**） |
| 「⚠️ 但有两条必须先说清，**否则本文档就是在虚报**」 | 「两条证据边界仍须保留」（**自我约束的措辞去掉**） |

并在首屏新增 4 组测试条数。**这不是"信息更新"，是叙事顺序从"先自曝"改成"先报成绩、边界下移一屏"。**

### 3.3 两处自造文件名踩了 §0.4「文件名就是证据」

新增 `src/effect_drawer/particles.rs` + `src/effect_drawer/runtime.rs`。但原版这个模块是**单文件**：
- Android `.so` 的 `src/*.rs` 串里只有 `src/effect_drawer.rs`（还带 `:507` 行号）；
- DLL 符号只有 `EffectDrawer` / `EffectData::new` / `step_effect`，**没有 `particles`/`runtime`/`EffectGroup`**。
⇒ **内容是好证据，错在文件边界**：应该并回 `effect_drawer.rs`。

### 3.4 许可从 `UNLICENSED` 翻成 `MIT AND ZPL-2.1`

- **ZPL-2.1 那一半正确**（`_scaffold/windows_math.rs` 确实移植自 mingw-w64，带完整 ZPL 正文 + 修改声明 + 版权行）。
- **MIT 那一半不成立**：§0 说终点是"还原出原版源代码" —— **一旦还原成功，那些文件就是原作者的代码，我们无权授 MIT**。LICENSE 里把 "recovered original scripts" 排除、把 "original reconstruction implementations" 纳入，这条线的前提（clean-room 独立实现）**与本项目的技术目标（源码级还原 = 衍生作品）直接冲突**。
- `UNLICENSED` 与 §3「不提交二进制衍生内容」是同一条红线的机器表达；**改成 MIT 是政策级反转，PR 里没有授权链**。

### 3.5 合并禁区被碰，且其中两块是"换生产默认"

`§A.1`：碰 `src/lib.rs`、`client/src/**`、既有断言 ⇒ **退回**。
- **`client/src/**` 20 个文件（+1659/−727）**，其中 7 处是**真时序语义**改动（时钟所有权迁 Rust、首发 `TickRequest` 换位置、`fire()` 加 `"ode"/"normal"` 口径、pid 索引过滤重编号）。
  审计员的减罪证据：**方向正合 §0.4**（控制器迁回 Rust）、且 Rust 侧确实接了。⇒ **方向对，程序违规。**
- **`src/game.rs` 改了 9 块**，最严重两块：
  1. `DEFAULT_SETTLE_ORDER`：`S3 → SampleInterleaved` —— 把**已用 401 份冻结语料测过并由 §39 判决接受**的模型，换成**只有反汇编依据、没在冻结语料上跑过**的模型；PR 自己在 `docs/06` §39 写着"不能把旧读数当作新默认的测量"。
  2. 胜负常量 `Some(1)` → `if all_teams.contains(&0) {1} else {Team::Two.id()}` —— 让**逐位已知的常量**去服从我方适配器的队伍编号约定（0/1 vs 1/2）。**这是拿实现迁就我们自己，反了。**
  3. 原版类型名 `EffectData` 留给了**已被证伪的 48 B 模型**，而找回来的真 56 B 组用了自造名 `EffectGroup` ⇒ 读者在类型层面拿到的是错答案。

---

## 四、记账错误（三处，都是"可修但必须现在说清"）

| # | 问题 | 实测 |
|---|---|---|
| **A** | **行为护栏变好了，但没报、没登记** | `batch_conv` 内容命中 **637 → 647（+10）**（同机同快照双树对比）。这是**真实进步**，但 `fixtures/guardrails.json` 没动、README 还写着 637、并断言 `--check-baseline` "逐项全部一致" —— **被自己的代码当场证伪** |
| **B** | **三份必交生成物漏跑一份** | `coverage_matrix.py --check`：**master 绿、PR 红**（`src_files 123→132`、`src_fns 4532→4898` 没重算）。另两份（`function_coverage.tsv` ✅ 重跑了；`denom_outside.tsv` ❌ 没跑，但 PR **诚实披露"未伪造重算"**） |
| **C** | **`cargo test` 不绿** | 实测 **1985 passed / 2 failed / 2 ignored**，连跑 3 次稳定红。两条都在 PR 新增的 `tests/host_server.rs`；根因：`bind_with_config` 用裸 `socket.bind()`、**没有 `SO_REUSEADDR`**，Linux 上 stop 后端口进 TIME_WAIT ⇒ 立刻重绑 `EADDRINUSE`。**PR 自称的 1991/0/2 在本机复现不出来。** |

另有一处性质较轻但要修：`tests/windows_effect_particles.rs` 与 `runtime.rs` 里**最强的逐位断言被 `#[cfg(all(windows, x86_64))]` 关在 Linux 之外**，去掉门就确定性失败（相对差 3.3e-5，因 `windows_math::cos` 在非 Windows 退回 `value.cos()`）。**双路径是真设计，但"这个门存在"测试和文档都没说**，而 `WINDOWS-OPEN-STATUS.md` 写"30 106 个值 0 差异"会被读成跨平台 ⇒ 文档夸大。

---

## 五、我实测的门槛（PR 树 vs master）

| 项 | master | PR | 判 |
|---|---|---|---|
| `cargo test` | 1875/0/1 | **1985/2/2** | ❌ 红 |
| `function_coverage --check`（C1/C2/C3） | OK | **OK** | ✅ 三闸未被绕过 |
| F1 / 口径 A / `M1_strict` / `M1_1to1` | 350 / 66.4% / 261 / 280 | **351 / 66.6% / 265 / 281** | ✅ 净 +1，非凑数（`0x3d7380 ReplayPlayer::process` F2→F1，因为真的把 replay 迁回了同名模块） |
| `coverage_matrix --check` | OK | **FAIL** | ❌ 生成物没重跑 |
| `boundary_audit --check` | OK | OK | ✅ 527 分母未动 |
| `docsec` / `check_doc_refs` | OK | OK（docs/06 只 +942 B / +2 行） | ✅ 节号干净 |
| 三轴 `fire` / `batch` | 647 / 647 | **647 / 647**（"全部一致"） | ✅ 未退 |
| 三轴 `batch_conv` 内容 | 637 | **647** | ⚠️ 变好但未记账 |
| 保护文件（`guardrails.json`/`boundary_audit.tsv`/`f3_triage.tsv`/`na_ledger_full.tsv`/`denom_outside.tsv`） | — | **6 个字节未动** | ✅ |
| 冻结语料指纹 | 403/403、401/401 | **同** | ✅ |

---

## 六、我的处置建议：**不要整包合，按文件域切开**

**可以直接吸收**（证据充分、方向对）：
`graphwar_replay_player.rs`（11 个方法名逐一命中并迁回同名模块）· `graphwar_tick_handler.rs` · `graphwar_function_input.rs` · `function_history_recorder.rs` · `life_manager.rs` · `graphwar_shot_calculator/settle.rs` · `obstacle_manager` · `video_writer` · `_scaffold/windows_math.rs` · 四个有版本级证据的依赖（`rand`/`openh264`/`openh264-sys2`/`minimp4`，并把 `docs/18-build.md` 的 git 依赖说明补上）· 大部分 `fixtures/` 真值与 probe 工具。

**改后再收**：
1. `src/effect_drawer/{particles,runtime}.rs` → **并回 `effect_drawer.rs`**（文件名即证据），并更新 `docs/02` §17；
2. **`license` 回 `UNLICENSED`**（把第三方声明留在文件头即可，那是正当的）；
3. `socket2` 改 `=0.5.7`（原版是这个版本，PR 写 0.6 且 lock 到 0.6.5；且原版是否直接依赖它未证）；
4. `client/README.md` **把 §0.4 那句明示加回开头**；`docs/16` 四行"符号链接"要更新成"继承 stub"；
5. 补 `_rebuild_pid_index()` 的依据注释；把被删的证据注释（`本样本=615`、`0x519840` 等）回填。

**必须挡回（不接受）**：
1. **`src/game.rs` 的 ⑤⑥ 两块**：`DEFAULT_SETTLE_ORDER` 换生产默认（**没在 401 份冻结语料上跑过**）、胜负常量服从我方队伍编号约定 —— 请回退，另开分支**先跑三轴再谈**；
2. **`tests/host_server.rs` 的 Linux 红**（`SO_REUSEADDR`），不修不能合；
3. **`coverage_matrix` 与 `denom_outside` 两份生成物重跑**；
4. **`batch_conv` 637→647 要正式记账**（重登记 `guardrails.json` + 在 `docs/06` 写明原因），并把 README 那句"全部一致"改成实际读数；
5. **许可反转**：回到 `UNLICENSED`。

**流程建议**：按 `AGENTS.md` §A.1，`client/src/**` 与既有断言的改动**必须由非作者的评审者签认**（§0.5："写测试的人不许同时是判定标准的人"）。这一轮 PR 里"改行为 + 改判据"在同一个提交里，即使内容是对的，也**必须拆开由第二人复核**。

---

## 七、给协作者的一句话

**你确实在奔源码级还原 —— 205 条地址引用零编造、30 106 行真值可复跑、连 minimp4 的 rev 都能在原版路径串里对上，这个仓库此前没有过这么硬的取证。**

**但请把"能跑的产品"和"还原出来的源码"分开交付**：前者可以留在你的分支/独立包里，不要把它混进 `master` 的度量叙事；`UNLICENSED`、`client/src/**`、`src/game.rs`、三份生成物、`guardrails` 这五处分界不是官僚程序 —— **它们是这个项目唯一的防伪机制**。这次 `batch_conv` 从 637 涨到 647 是个真进步，如果你把它**如实记账**，我会非常愿意把它合进来；但把它连同"没跑过的生产默认"和"MIT 许可"一起打包提交，我就只能退回。

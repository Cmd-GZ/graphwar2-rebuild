# 06 · 如何证明复原是对的（证据分级 / oracle / 活体 harness）

逆向最怕"看起来像"。本仓库的每条结论都标注证据等级，并说明它凭什么成立。

**本文件的结构**（2026-11 归并后，原 `11`/`20`/`21`/`22`/`23`/`26` 六篇并入）：

| 节 | 内容 |
|---|---|
| §1–§11 | 证据分级、静态 oracle（unicorn / 差分测试）、工具链现状与已知边界 |
| §12 | **调用图的盲区**：函数指针派发怎么补（原 `11`） |
| §13 | **活体 oracle**：frida 注入真进程（原 `20`） |
| §14 | **原版游戏 harness**：五条被否证的路 + 最后怎么跑起来（原 `21`→`22`） |
| §15 | **用真实对局验证与取证**：采样器 69/69、`shot_calc`/`life_entry` 形态、harness 当玩家（原 `23`/`26`） |
| §16 | 手段选择顺序 |

> ⚠️ **审计 2026-11-08（读本文件前先看这两条）**
> ① **`dispatch/` 不在本仓库**：`dispatch/NN-*.md` 是当轮任务书，每次合并后都从 master 移除
> （最近一次 `ee41ff23`）。本文件 9 处「任务书：`dispatch/…`」已去掉链接、只留**轮次标识**；
> 要看原文得找回对应分支/历史，**它不是可点的证据**。
> ② **逐轮日志已搬走（2026-11-08）**：§24–§43 现在在 [`archive/155-round-log.md`](archive/155-round-log.md)
> （内容未改、节号不变），那里面每个数字都带轮次日期，是**当轮读数**，不是现行基线；本文件 §24 只留索引。
> 现行值只看 `fixtures/guardrails.json` 与 `docs/HANDOVER.md` §1.3
> （2026-11-08：内容 647 / 647 / 633，种类序列 1075 / 1075 / 1075，死亡 366/385，挖洞 207/294）。


## 1. 证据分级

- **结论**：全仓每条结论必须落四档之一 —— **逐位**（与真二进制逐字节/逐位对拍：解析器、求值器、采点）/ **观测**（读到了字节、指令、字符串或调用点，未做端到端验证：常量地址、调用链、事件字段）/ **推断**（由名字、规模、调用关系推测，未证实：大多数模块职责）/ **未知**（明确没有证据：命中判定、障碍裁剪）。
- **证据**：无独立证据（本节是判据本身）；落地见 §2–§9 与 §17。
- **档位**：定义节，不适用；判据要求"推断"必须写出来，不确定宁可留空也不编。

## 2. 三条腿的 oracle

- **结论**：stripped 二进制没有符号，用三样互相校验：①**函数边界以 Ghidra 函数表为准**（13503 条，其中 13263 条落在 `.text`）；②**capstone 建 rip-relative 交叉引用 + panic 字符串锚定**，把代码定位到 `src/xxx.rs:行号`；③**unicorn 指令级模拟器当预言机**（把 `.so` 映射进 unicorn，按普通函数调用 `parse`/`eval`/`calculate_path`，读回真实输出）。
- **证据**：第 ③ 条需 hook `__rust_alloc/realloc`、`memcpy`、`bcmp`、`getrandom`、`posix_memalign`、`__tls_get_addr` 等少数外部符号；它把"真二进制"变成可批量调用的函数，差分测试的前提就是它。
- **档位**：观测。
- **否证**：~~`.eh_frame` 恢复出 13430 条"真实函数"~~ 当年写错了 —— 那份解析是坏的，与 Ghidra 只交集 2 条、大量地址不是指令边界（见 `docs/02-module-map.md` §12）；现行口径见 §11。

## 3. 差分测试结果

- **结论**：四套定点/随机差分全部**逐位相同**，合计 **2552 条点序列**、逐点比对无差异：`tools`… 上游 `analysis/difftest.py` 定点网格（11 函数 × 4 起点 × 4 步长 × 2 方向 × 2 模式 = 704 例）、`analysis/fuzz.py` 随机语法树（深度 1–3，1200 例多 seed）、`analysis/difftest_parser.py`（73 正常 + 17 病态）、`analysis/final_verify.py` 端到端含修正串（648 序列 + 40 串）。
- **证据**：`analysis/difftest.py` · `analysis/fuzz.py` · `analysis/difftest_parser.py` · `analysis/final_verify.py`（上游仓库，见 §7 复跑命令）。
- **档位**：逐位。

## 4. 独立复核（本仓库建立时重跑）

- **结论**：上面四套在本仓库建立时**重新执行过**（不是引用旧结论），输出逐条对上：`ok 704 bad 0` / `done, mismatches: 0 of 300` / `73/73 match ; 17/17 match` / `checked 648 point sequences; mismatches: 0 ; correction terms OK`。
- **证据**：复跑命令见 §7；四份脚本均在 `analysis/`。
- **档位**：逐位（复核记录，非新结论）。

## 5. 对抗性抽查（网格之外）

- **结论**：网格之外的非常规参数（`|x0|` 贴边 24.99/25/30、`step` 取 50 / 1e9 / 3e9 / 负数、`ln`/`tan`/`1/x` 等奇点函数）**299/300 一致**；唯一差异是退化情形：`ln(x)`、`x0=-24.99`、`step=49.99` 时真二进制给 **1 点**、复刻给 **2 点**（同一组参数下 `sin(x)` 两边都是 2 点）。
- **证据**：该差异触发面窄（`step` 接近 50 + 起点贴 `|x|=25` + 函数在负半轴无定义）；真二进制在退化情形更保守（提前放弃）。服务端 `step` 恒为 `0.01`，该组合**游戏不可达**。**无独立证据**：一次性抽查脚本未入库，读数即本节结论。
- **档位**：逐位（游戏可达参数域内）；域外为**已知差异**。
- **结论更正**：准确表述是"**在游戏可达参数域内逐位一致**"，不是无条件全域一致。

## 6. 交叉验证：换一个反编译器

- **结论**：换工具、换会话、换 Ghidra 版本（12.1.4 经 REA 重反编译 `calculate_path`）后，四条判据常量逐条相同：点数预算 `200.0 / local_98`、二分上限 `100`、容差 `0.001 <= ABS(dVar8 - local_98)`、边界 `((NAN(a)||NAN(b)) || 25.0 < ABS(x)) || 15.0 < ABS(y)`。
- **证据**：四条常量与 §29 的逐指令对拍一致；反编译文本本身是 gitignore 产物 ⇒ **无独立证据**（可复核的是 §29 的地址读数）。
- **档位**：观测（静态读数）。
- **否定项**：这排除了"某次分析配置错了"这一类解释。

## 7. 复现

- **结论**：上游那套对拍一条命令即可复跑（需 Python venv），本仓库的全部逐位结论以它为标准答案。
- **证据**：
  ```bash
  cd ../      # 上游分析仓库
  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
  .venv/bin/python analysis/difftest.py
  .venv/bin/python analysis/fuzz.py 300 7
  .venv/bin/python analysis/difftest_parser.py
  .venv/bin/python analysis/final_verify.py
  ```
- **档位**：观测（可复跑）。

## 8. 复原代码的自我约束

- **结论**：本仓库的 Rust 实现**不自我证明** —— 任何改动都必须回到 §3/§7 那套对拍，以真二进制输出为准；冲突时错的一定是本仓库。
- **证据**：无独立证据（规矩节）。
- **档位**：不适用。

## 9. Rust 复原的验收方式

- **结论**：`cargo test` 读的是 `fixtures/*.tsv` 里的真值，不是"跑通就行"：`fixtures/parse.tsv` 37 例（真值＝已验证的 Python 参照实现，其对二进制做过 90 例对拍）、`fixtures/eval.tsv` 70 例（真值＝**真二进制**，unicorn 调 `0x4eb9d0`）、`fixtures/path.tsv` 224 例（真值＝**真二进制**，unicorn 调 `0x3c2530`，含 flip × ode 全组合）；另有 6 条把常量钉在 `.rodata` 比特上的断言。
- **证据**：`tools/gen_fixtures.py`（脚本里写明每类真值的确切出处：**不要把"对照 Python"和"对照二进制"混为一谈**）；`0x4eb9d0` · `0x3c2530`。
- **档位**：逐位。
- **口径**：比较语义与上游一致 —— 数值用 `==`（因此 `-0.0 == 0.0`），NaN 只要求双方都是 NaN，不比较载荷位。

## 10. 移植过程中抓到的两个真问题

- **结论**：两个都不是"Rust 写错了"，而是**参照实现与二进制不一致**（逆向收益）：
  ① **`log`/`ln` 在 `x ≤ 0` 的判据是 `v <= 0`** ⇒ 二进制给 `NaN`（含 `0` 与 `-0.0`），参照实现给 `-inf`；次正规数 `1e-320` 仍正常计算，所以不是下溢保护而是显式定义域检查。后果真实：`NaN` 让曲线立刻终止，`-inf` 会让二分继续。
  ② **除零的符号规则**：参照实现是 `math.copysign(inf, a) * math.copysign(1, b)`；Rust 是 `x.copysign(y)`（取 `x` 的量值、`y` 的符号），参数顺序写反则 `1/0` 得 `0` 而非 `+inf`。`fixtures/` 里的 `div` 用例就是为这条准备的。
- **证据**：`fixtures/parse.tsv` 的 `div` 用例；上游已按 ① 修正并回归。
- **档位**：逐位（判据来自二进制行为）。

## 11. 工具链现状与已知限制

- **结论**：可用能力与代价：**capstone 快速索引**（反汇编 + rip-relative 交叉引用，2.5 分钟，产出 139 MB `insns.pkl` / 19 MB `xrefs.pkl`）；**函数边界**＝Ghidra 函数表 13503 条（13263 在 `.text`，来自 `analysis/funcstarts_ghidra_va.pkl`）；**模块归属**观测 544 / 扩散后 885（占 13263 的 6.7%，见 `docs/02-module-map.md` §8/§10）；**Ghidra 12.1.4 反编译**首次全量约 19 分钟；REA 的 MCP 原生分析受客户端超时限制。
- **证据**：地址换算口径（现行）＝ `Ghidra 地址 = ELF 虚地址 + 0x100000`；`analysis/funcstarts_ghidra_va.pkl` 文件名里的 `_ghidra_va` 是误导，里面的值**就是** ELF vaddr（见 `AGENTS.md`「反复踩过的坑」）。
- **档位**：观测。
- **否证**：① ~~模块归属 483 / 3.6%~~ 是旧边界下的数，**作废**；② 第一版用的 `.eh_frame` 函数边界（上游 `funcstarts.pkl`）与 Ghidra 只交集 2 条、大量地址越出 `.text` ⇒ **"反汇编漂移"的判断是错的**，现在一律以 Ghidra 函数表为准（详见 `docs/02-module-map.md` §12）。
- **负结果**：这个 `.so` **没有 `.dep-v0`（cargo-auditable）段**（`inspect_rust_binary` 确认）⇒ 无法从依赖清单反推 crate 结构。

## 12. 调用图的盲区：函数指针派发（原 `11`）

- **结论**：`0x3c2bc0`（开火结算）与 `0x5eb57d`（掩膜测试的薄包装）**本地索引里零调用者、Ghidra 的 `procedure_callers` 也是空**，但它们并非死代码 —— 它们是经**函数指针**调用的：Rust 的 `dyn Trait`/闭包被编译成「`.data.rel.ro` 里一个指针槽 + 运行时间接跳转」，静态调用图与 Ghidra caller 列表都断在这里。
- **证据**：方法＝用 `analysis/relocs.pkl`（`R_X86_64_RELATIVE`：槽位 → 目标地址）反查指针槽，再用 capstone 交叉引用找"谁引用这个槽"；工具 `tools/ptr_slots.py <vaddr>`。观测结果：`calculate_path` `0x3c2530` 的槽被 `0x3c2bc0` 与 `0x3e2830`（`graphwar_target_manager.rs`）间接调用；`shot_calculator` `0x3c2bc0` 的槽被 `0x470eb0`（`graphwar_game_state_manager.rs`）与 `0x51a750`（`graphwar_function_evolutionator.rs`）间接调用；`mask_test` `0x4f15b0` **无指针槽**，调用者全是直接调用。
- **档位**：观测。
- **两条推断的现状**：`function_evolutionator` "模拟开火"（拿到整个开火结算函数）⇒ ✅ **成立**（AI 把候选函数当一次真实射击跑）；`target_manager` 也算曲线 ⇒ 🔶 **仍未验证**（该模块本身未解，`docs/02-module-map.md` §13.4）。
- **方法学结论**（已写进 `docs/00-status.md` §6）：只看直接调用会以为某函数是死代码；补法是重定位表反查指针槽 → 交叉引用找使用者；**仍有盲区** —— 经寄存器/结构体字段传递的函数指针（非静态槽位）看不到 ⇒ 任何"没有被调用"的判断必须写成"**未观测到调用**"。全文：`docs/archive/11-dispatch.md`。

## 13. 活体 oracle：frida 注入真游戏进程（原 `20`）

- **结论**：手段谱系的分水岭 —— 静态反编译只能答"代码长什么样"，unicorn 只能答"**纯函数**返回什么"，**frida 注入运行中的游戏**能答"内部函数实际返回什么、实际被调用多少次"（代价：需要先造出合法 Rust 对象才能传复杂参数）。
- **证据**：工具 `tools/frida_live.js` —— `node tools/frida_live.js modules`；`node tools/frida_live.js call <rva-hex> <ret-type> [arg-type:value,...]`。`rva` 用**虚地址**（`base + rva`）；Ghidra 地址与虚地址差 `0x100000`（`FUN_00a302b0` ↔ 虚地址 `0x9302b0`）。实测真进程内：模块基址 `0x7f44e1e00000`、`size` 10241312。
- **档位**：观测（真进程实测）。
- **否证**：`0x9302b0` 的旧读法两错 —— `docs/archive/08-plane.md` 早先说它是 `round`（错），后按掩膜反推说"截断"；**活体调用定案 `floor`**（`2.7→2`、`-2.7→-3`、`8.718→8`）。对光栅化没有影响（输入是 `sqrt(...) ≥ 0`，`floor` 与向零截断等价），像素结论仍成立，但**函数身份必须写准**。
- **边界**：能 —— 标量参数调任意内部函数、读返回值、枚举模块、读写内存、hook 看调用序列；不能 —— 直接构造 `Arc`/`Vec`/`StringName` 当参数；headless 无输入 ⇒ 光有注入能力**驱动不了对局**（由 §14 的 harness 解决）。环境坑：REA 自带 frida 报 `Could not locate the bindings file`（npm `allowScripts` 拦了安装脚本，`npm install-scripts approve frida` + `npm rebuild frida` 修）；REA 的 MCP 进程会缓存启动时的失败 ⇒ 绕过 REA 直接用 frida 的 Node API；**每次 bash 调用是独立 PID 命名空间** ⇒ 必须 spawn 模式（frida 自己拉起游戏再从同一进程树 attach）。原文：`docs/archive/20-live-oracle.md`。

## 14. 原版游戏 harness：从"不可达"到"能开一局"（原 `21` → `22`）

- **结论**：五条路当年全否，最后靠"**替换而非修字节码** + **删 `project.binary`**"跑起来：原版 `GraphwarRootNode`（Rust 写的游戏根节点）能在我方工程里建起整棵子节点并开一局真实对局。
- **证据**：`tools/make_placeholders.py`（生成 149 svg + 16 png 同名占位）+ 自己的 `Ad_holder.gd`（`extends Control` + 5 个信号）替换编译字节码 `Ad_holder.gdc`（1699 字节，`GDSC` 魔数、无符号表，改不动）+ **删掉游戏自带的 `project.binary`**（它覆盖我方的 `project.godot`，症状是"引擎只打印 banner 就无限加载资源"）。复现：`cd godot-live && rm -f project.binary && python3 ../gw2-rebuild/tools/make_placeholders.py . && godot --headless --editor --path . --quit && godot --headless --path .`（`godot-live/` 是本地产物、已 gitignore）。
- **档位**：观测（真机运行）。
- **被否证的五条**（负结果，仍有价值）：① 从 GDScript 调原版逻辑 —— 原扩展只注册 12 个类、25 个方法且几乎全是 UI 回调（`AxisDrawer`/`EffectDrawer`/`GraphwarLanVBox`/`GraphwarLongPressAnimation` **零方法**），玩法逻辑不对外；② 真游戏 headless 观察 —— 停在主菜单，12 个关键函数 hook 8 秒**全部零调用**（`calculate_path`/`parse_function`/`eval`/`rasterize`/`point_test`/`mask_ctor`/`turn_a`/`turn_b`/`life_entry`/`shot_calc`/`levelgen_a`/`levelgen_b`）；③ 用原始场景自建 harness —— AdMob 原生插件缺失（`Ad_holder.gd` 解析失败 ⇒ `play_screen` 连带失败）+ 包里只有 `.import`/`.ctex`、源 `.svg` 不在包内；④ `ClassDB.instantiate("GraphwarRootNode")` —— 根节点自己就要拉起整条 UI 场景，无资源时 panic `failed to load resource at 'res://axis_option_0.svg'`；⑤ 补桩 + 占位资源 —— 资源障碍解除但卡在 `Ad_holder.gdc` 改不动（**正解是替换**）。当时那句"玩法逻辑没有可复现的真值来源"**已作废**。
- **按钮链路**（枚举摸出来的）：`MainMenu <...>/VBoxContainer2/LocalButton`(Battle) → `LanLobby <...>/CreateButton`(Create Game) → `GameSetup <...>/OptionsContainer/AddBotButton` → `AddBotPopUp <...>/AddBotButton`(选难度) → `GameSetup <...>/StartButton`(Start)；按完 `ScreensControl` 的可见子节点从 `GameSetup` 变成 **`PlayScreen`**。**坑**：`AddBotPopUp` 打开时会挡住 Start；不加 Bot 直接 Start **静默无操作**（不报错、也不切屏）。
- **玩法函数确实在跑**（`tools/hook_live_game.js`）：默认回合时限太长时 Bot 不动手（45 秒里 `shot_calc`/`calculate_path` 都是 0）；在 GameSetup 先按 `TurnTimeButton` 两次、再按 `TurnModeButton` 把节奏调快，60 秒内得到完整覆盖 `shot_calc` 159 / `calculate_path` 159 / `parse_function` 66 / `turn_a` 2075 / `turn_b` 2085 / `life_entry` 12 / `levelgen` 1+1 ⇒ 开火链路（解析 → 采点 → 结算）在真实对局里被完整执行 159 次。原文：`docs/archive/21-oracle-limits.md`、`docs/archive/22-live-game-harness.md`。

## 15. 用真实对局做验证与取证（原 `23`、`26`）

- **结论**：拿真实对局做真值**可行**：采样器在真实对局里**逐点一致 69/69**。
- **证据**：`tools/capture_path.js`（frida 拉起 harness 并自动开局，在 `calculate_path` 虚地址 `0x3c2530` 上挂钩）—— **onEnter** 读 `rdi` 输出 Vec、`rsi` tokens Vec、`rdx` flip、`rcx` ode、`xmm0/1/2` = `x0`/`y0`/`step`；**onLeave** 读输出 Vec（`cap,ptr,len`）里的点序列，每点 16 字节 `f64 x, f64 y`；token 按 `{u64 tag, f64 value}` 共 16 字节解析。产物 `.rea-work/captured_path.json`（已失效，数字以此处为准）：两次调用都是真游戏 69 点 / 我方 69 点逐点一致，`x0=9.175978751627657 y0=-2.447450870359054 step=0.5 flip=True ode=False tokens=3`。
- **档位**：观测（真机单次运行）；算法在此参数下逐位。
- **边界**（必须一起读）：① 抓到的 `step=0.5` **不能**推出"实况步长是 0.5" —— 实况是 **0.01**（服务端常量 `0x3f847ae147ae147b`）；抓样来自我方 harness，可能不走服务端配置分支，**为何是 0.5 仍未查**；⇒ 这条 69/69 只证明"`step=0.5` 下算法逐点一致"，**不覆盖实况 0.01**，0.01 的证据在 oracle 24/24（`docs/archive/91` §8）与 82 发停点对照（`docs/archive/86` §2.0/§14）。② 士兵坐标是**连续值**（不是整点），与"换算成像素才取整"一致。
- **开火结算与生命只到形态、未成规格**：`tools/capture_args.js` 抓 `shot_calc`（159 次/局）—— 调用前 `rdi` Vec `[cap=3, ptr, len=3]`、调用后 `[cap=8, ptr(新), len=5]`，`xmm0=0.5`（就是 step）、`xmm1=xmm2=0`；`life_entry`（12 次/局）—— `rdi` 固定上下文指针（12 次相同）、`rsi` = 230/231/233/234（士兵 id 之类）、`rdx=1, rcx=0`。⇒ `shot_calc` 是"往事件表里追加"的形态，但每个元素的字段布局**没解**；12 个样本不足以推出伤害/死亡规则。**档位：观测（形态）/ 未知（规则）。**
- **harness 当玩家用**：进对局按上节按钮链路；开火按钮 `PlayScreen/.../RightControls/HBoxContainer/FireContainer/FireButton`（对局开始后 `FireContainer` 有 2 个子节点 `ClipButton` + `FireButton`），`emit_signal("pressed")` 就能**真的开火**（协议里出现 `{"FunctionFireRequest":{"player_id":229}}`）；函数输入节点用 `find_children("*", "GraphwarFunctionInput", true, false)` 找到唯一一个。
- **仍卡住的一条**：想让玩家提交**非空函数**，试过 `fi.on_text_change("0")` / `on_text_submitted("0")` / `on_text_change("0"); force_update_cb(); on_text_submitted("0")` 三种组合都不生效（协议里 `FunctionUpdateRequest` 始终是 `{"player_id":229,"function":""}`）；节点内部**没有** `LineEdit`/`TextEdit` 子节点（`find_children` 返回 0）⇒ 文字是 Rust 自绘、状态在 Rust 内部，`on_text_change` 只是"内容变了"的回调、**不是**"设置内容"的接口。⇒ **程序化设置玩家函数的入口未知**，要继续得逆向 `GraphwarFunctionInput` 内部状态或模拟真实按键事件。**档位：未知。**
- **这套手段的能力边界**：能拿真值（`calculate_path`/`shot_calc`/`life_entry` 的入参与返回值可直接读）；**不能**按需制造场景（玩家函数注入没打通，只能等 Bot 随机撞上）；**不能**复现一局（出场顺序/颜色/AI 搜索依赖 OS 熵）；界面侧能量驱动（按钮可脚本化点击，且已证实等价于真点，`docs/archive/92` §3）。同批抓到的 AI 提交函数样本（`k*x` 过原点为主）收在 `docs/13-ai.md` §2.1。原文：`docs/archive/23-live-verification.md`、`docs/archive/26-harness-control.md`。

## 16. 手段选择顺序

- **结论**：按顺序用：①**读现有文档/已有反汇编结论**（能查到就别重新逆）；②**`objdump`**（要精确指令字节：判据、常量、调用点）；③**frida 运行时观测**（要"实际怎么跑"，例如 25 s 上限就是运行时确认的）；④**REA 伪代码**（只有 ①②③ 都给不出结构时，用来快速看懂控制流）。
- **证据**：REA 的定位、静默陷阱与强制前置检查见 `docs/archive/90-anti-waste.md` §2.6–§2.8（注意：`§2.6/§2.7/§2.8` 是归档件里的小节号，不是本文件的小节号）。
- **档位**：方法约定，不适用。

## 17. 整机"逐位相同"的口径 —— 以及哪几处**证明做不到**

- **结论**：单条结论的等级见 §1；整个复原品的验收标准是**逐位相同**，可判定的写法＝「给定**相同的输入序列**（同一份回放的消息流，或同一串客户端请求）、**相同的启动配置**（模式四元组 / 种子 / 难度）、且**没触发 25 s 墙钟截断**，那么我方与真游戏在**每个 tick 的状态**、**每条广播消息的字节及其在一批内的顺序**、**每条弹道的每个采样点**上完全相等」。三条（状态、消息字节、几何）全满足才叫逐位。
- **档位**：验收口径；逐位。
- **做不到的三处按"结果是否由输入决定"分类**（"是不是随机"不是有用的轴）：**A 可复现、但缺一份尚未捕获的熵** —— **回合出场顺序**（`HashMap` 迭代序，键来自 `getrandom`）：拿到那份熵 + 还原表结构就能逐位；**B 本质不由输入决定** —— **25 s 墙钟截断**（取决于机器速度）、**多客户端竞态**（取决于调度）：只能退化口径。
- **A 类的实测**（`docs/12-rng.md`）：`0x47dec0` 的内联 SipHash 键就是 `[rdi]` 的 16 字节 `getrandom` 原值（每建一个 map 的 k0 加一）；**钉住它**以后跨进程顺序完全一致；**连 ChaCha 种子一起钉**之后，两次独立进程 **345/370 帧逐字节相同、43/48 类消息完全相同**，只剩 tick 字段不同（已知的 B 类）。⇒ A 类门槛比原先写的高：需要「每线程 16 字节 + 每个 map 的创建序号 + 实体 id 分配」，后两样在真机上会漂移。出场顺序**就是随机**，只不过来自**另一条独立熵流**（OS `getrandom` → SipHash key），与已验证的 ChaCha 主流不是一回事；`docs/12-rng.md` §2–§3 用 9 局否证它来自 ChaCha 流，但那只是"排除了这条流"，**不是"排除了随机"**。
- **要逐位得凑齐三样**：①**算法**（可精确钉死：二进制里有 `/rustc/ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96/`，该 commit 唯一确定 std 版本 ⇒ `RandomState`（SipHash-1-3）与 hashbrown 表布局的实现版本）；②**键**（`getrandom` 的 16 字节，**没捕获** —— 同算法不同 key 迭代序就不同，所以"保证算法一样"只能保证分布一样）；③**表几何**（容量、增长时机、插入顺序）。现状：① 能钉，② 没抓，③ 没还原 ⇒ **归 A 类，不是"做不到"**。现有证据：出场顺序见 `docs/12-rng.md` §2/§3/§5/§9（§5 判为 HashMap 迭代序＝**推断**）；25 s 墙钟见 `docs/13-ai.md`（同一次运行两种结局都出现过）；多客户端竞态见 `docs/09-network.md` §5（**推断**，没抓到过两路同时到达的样本）。
- **退化口径**（可判定）：出场顺序与**广播批内顺序**按回放给定的顺序消费（回放已把顺序固定），而不是"同种子复现" —— `docs/12-rng.md` 实测开局那批"全量重发"的 **13 类消息顺序逐局不同**，约占一局 **45%** 的报文；墙钟只在**未截断**的运行上要求逐位（被截断的只要求"截断点之前的全部代逐位"）；竞态只要求"给定同一条消息序列，状态转移函数逐位"。
- **最有力的验收手段＝回放对拍**：回放是 gzip + JSONL 的**完整消息流**（`{"event":{...},"tick":N}`），同时固定了出场顺序、墙钟截断的后果、网络到达顺序。做法：①把一份回放的事件流喂给我方服务端/状态机；②每处理一条事件比较**我方状态**与回放推出的状态（`tools/replay_state.py` 已是这套）；③再比较**我方本该发出的下一条消息**与回放里的下一条（逐字节/逐字段）；④全过＝"在真实输入分布的覆盖下逐位相同"。
- **最大的一块空白**：`tools/parse_replay.py`、`tools/replay_state.py`、`examples/replay_compare.rs` 已能读和比对**状态**，**还没有**"预测下一条消息并逐字节比对"这一环 —— 别当成已完成。**档位：未知（空白项）。**
- **三类容易被"能跑"掩盖的偏差**（只有专门对拍才抓得到）：**浮点运算顺序**（同样的公式 `a*b + c*d` 与 `fma`/不同结合顺序末位不同 ⇒ 用真二进制当 oracle 逐点比，`fixtures/path.tsv` 就是这么来的）；**JSON 数字序列化**（`1.0` 写成 `1`、`1e6` 写成 `1000000.0` ⇒ 逐字节比抓包/replay 原始文本，别 parse 后再比）；**HashMap 的其他用途**（除出场顺序，障碍/玩家遍历是否也走 HashMap？**未查** ⇒ 审 `tools/ptr_slots.py` + 运行时换插入顺序看输出是否变）。
- **一句话**："能跑"是必要条件，"逐位"是验收条件。谁把"能跑起来"写成"已复原"，就是没读这一节。

## 18. 验收清单（每条都能照着跑）——原 `49-verification-checklist`

- **结论**：完整可跑清单在 `docs/archive/49-verification-checklist.md`；本节只剩前置（本仓库 `cargo test` 不需要游戏二进制，因为 `fixtures/` 已入库）。
- **证据**：前置＝`CARGO_HOME` / `CARGO_TARGET_DIR`（现值见 `AGENTS.md`「常用命令」：外部件全在 `$PWD/.reference/`），需要二进制的条目另需把 `libgraphwarrust.so` 放进仓库根或建软链。
- **档位**：观测（命令可跑）。
- **否证**：原文的 `$PWD/../.cargo-home` / `../.venv` 是**另一套 checkout 布局**（仓库在 ws 下一层），在现主机不成立；现行写法见 `AGENTS.md`。

## 19. 覆盖面矩阵："我的绿"到底盖住了多大一块——原 `88-coverage-matrix`

- **结论**：游戏模式的实际空间＝`TurnMode`（`SequentialTurns`/`SimultaneousTurns`）× `FunctionMode`（`NormalFunction`/`DiffEqFunction`）× `TimeMode`（`Timer30s/1m/2m/3m/5m/Inf`）× `AxisMode`（`EveryUnit`/`EveryFive`/`OnlyMain`/`NoAxis`）＝ 2×2×6×4 = **96** 种；但**真正影响物理的只有 2×2 = 4 格**：`FunctionMode` 影响（Normal 用 `y=f(x)`，DiffEq 用 **RK4 积分**（`graphwar_path_calculator::calculate` 的 `Mode::Ode`），生成器变量槽也变）、`TurnMode` 影响（Sequential 每回合一发 / Simultaneous 同 tick 多发同时结算）；`TimeMode` 只影响玩家思考时间、`AxisMode` 只影响坐标轴绘制 ⇒ 都不影响物理。
- **证据**：取值全部从 replay 实测；全文 `docs/archive/88-coverage-matrix.md`。
- **档位**：观测。
- **教训（本节起因）**：`SimultaneousTurns` 是用户实际去玩才暴露的 —— ✅ 是在**采样到的那个表面上**绿，而那个表面本身从来没被枚举过 ⇒ **"全绿"不等于"复原了游戏"**。

## 20. 复现手册：怎么确认这些代码是对的——原 `16-reproduce`

- **结论**：两个仓库分工固定：上游 `Cmd-GZ/graphwar2-analysis` 放曲线算法论证（`REPORT.md`）+ 对拍工具链（`analysis/`）+ 已验证的 Python 参照实现；本仓库 `Cmd-GZ/graphwar2-rebuild` 放复原实现（Rust）+ 观测/推断记录（`docs/`）。本仓库**不包含**二进制、反编译产物或夹具以外的原始数据；上游也从没收录本仓库任何文件（`git -C .. ls-files | grep gw2-rebuild` 应为 0 行）。
- **证据**：跑测试不需要二进制 —— `export CARGO_HOME=$PWD/.reference/cargo-home CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target && cargo test --offline`（`fixtures/` 已提交是刻意的）。夹具真值来源：`fixtures/parse.tsv` 37 例＝上游 Python 参照实现、`fixtures/eval.tsv` 70 例＝**真二进制** unicorn 调 `0x4eb9d0`、`fixtures/path.tsv` 224 例＝**真二进制** unicorn 调 `0x3c2530`、`fixtures/module_map*.tsv`＝静态索引（**不是真值**，是归属统计）。重新生成（需二进制与 venv）：`.reference/venv/bin/python tools/gen_fixtures.py`。
- **档位**：逐位（夹具档位按行区分：Python 参照 vs 真二进制）。
- **标准答案在上游，本仓库不自我证明**：`cd .. && .venv/bin/python analysis/difftest.py`（768 例＝原 704 + 64 条早停回归用例）/ `analysis/difftest_parser.py`（90 例）/ `analysis/final_verify.py`（648 + 40）/ `analysis/fuzz.py 300 7`。冲突时**错的一定是本仓库**。
- **环境坑（都踩过）**：`npm EROFS` ⇒ `~/.npm` 只读，用工作区内 `npm_config_cache`；`/tmp` 文件消失 ⇒ 按命令独立的 tmpfs，中间产物写进工作区；`cargo` 找不到 registry ⇒ `~/.cargo` 只读，设 `CARGO_HOME` 到工作区；git push 报 ssh 配置错 ⇒ `/etc/ssh/ssh_config.d/` 权限问题，用 `GIT_SSH_COMMAND="ssh -F /dev/null"`；REA 工具调用 60 秒超时 ⇒ 注册里加 `toolCallTimeoutMs: 1800000`；反编译里 `_DAT_xxxx` 读不对 ⇒ 那是 Ghidra 地址，减 `0x100000` 才是原始字节。
- **改本仓库的规矩**：①**不得**把推断写成结论（每个结论要能指到"观测"或"推断"）；②改 `src/` 的行为后 `cargo test` 必须仍全绿，夹具要更新说明真值变了、必须回到 §4 用真二进制复核；③新观测先进 `docs/` 再写代码（顺序反了会把猜测固化成实现）；④上游 `REPORT.md` 与本仓库冲突时先判谁错：上游错就修上游，否则改本仓库。全文：`docs/archive/16-reproduce.md`。

## 21. 回放消息级对拍：从 0–1/400 到 71/400

- **结论**：380+ 份真回放能**逐条对拍**了（喂进 `game::Match::fire`，比"我方产出的报文"与"回放里的报文"）。按发货状态（`fire` 用 step=0.5、不支持 DiffEq）只有 **18/1079 个结算批逐字节相同**；但几何探针显示**换回真服务端的 0.01 步长后，739 发里 605 发的 `end_x` 逐位相同**（step=0.5 时只有 27 发）⇒ **最大的一处缺口不是物理，是 `src/game.rs:516` 那个写死的 `0.5`**。
- **证据**：`src/game.rs:516`；几何探针 605/739 vs 27/739。全文：`docs/archive/136-replay-diff.md`（口径与语料统计，数字已被 `142` 取代）、`docs/archive/142-diff-converge.md`（收敛原因与四条修正）。
- **档位**：逐位（`end_x` 探针）/ 观测（批级逐字节 18/1079）。
- **剩下的过不去不是"口径松不下来"**，而是 `game.rs::fire` 把三个模式相关的决定**写死了**：采样模式恒 `Normal`、修正文本恒加后缀、死亡特效恒 `DeathEffect`；外加**爆炸点不是采样器停点**这一条没被认出来。四条都有回放真值，改完涨 70 倍。

## 22. 防无用功守则（失败清单与对策）——原 `90-anti-waste`

- **结论**：六种失败模式（按实际发生次数排），每种都有对策：①**不查权威来源就写常量**（`step=0.5` 硬编码，而 `AGENTS.md` Hard facts 写着 0.01 ⇒ 4 轮分析作废）⇒ 常量先查 `AGENTS.md`/`fixtures/`；②**测量工具没验证就下结论**（提取器取空函数、对比工具没做掩膜走查、死亡数重算 ⇒ 3 轮）⇒ 先做**正对照**；③**拿"看起来对"当验证**（0.5 步长下停点差 0.13 骗过好几轮）⇒ 只认逐位；④**实验改动没回滚干净**（`lo=mid` 用 `/tmp` 备份、per-command tmpfs 丢失，坏代码被提交 ⇒ 1 轮）⇒ 备份放工作区 + 提交前看 diff；⑤**等被人指出才发现功能缺口**（`SimultaneousTurns`/`Player`/`Replays` ⇒ 3 次）⇒ 先用 §19 的矩阵枚举表面；⑥**复现失败时归咎于对方**（实际是参数错、漏外层括号）⇒ 先自查输入。
- **证据**：全文 `docs/archive/90-anti-waste.md`；`AGENTS.md`「合并纪律」是这套守则的制度化。
- **档位**：方法约定。

## 23. 三条与步长有关的旧记录（都带勘误）

- **结论**：三篇旧记录的数字全是在 **step = 0.5** 下测的，而**实况步长是 0.01**（见 §3 与 `docs/04-path-sampling.md`）—— 结论未被推翻，但**引用时必须换口径**。①**活体碰撞端到端**：真实一局抓包 → 起点+函数 → 轨迹 → 掩膜 → 首次碰撞 全链路对上，残差 0.228/0.460/0.433/0.393 是 0.5 折线的离散化量级；0.01 下同类比较残差是 **1e-6 ~ 4e-4**。②**按回合配对的精确回放**：致死集合一致，偏差 0.394/0.159 同样是 0.5 口径；0.01 下的逐发强证据是 82 发并集 **152/152**。③**实况步长 = 0.01**（82 发里曲线完整的 63 发，停点中位差 0.000000）；早停缺陷根因＝二分复检漏写 `hi = mid2`（`0x3c2a0a`），已修复并 **24/24 逐点相等**（`docs/04-path-sampling.md` §9）。
- **证据**：`0x3c2a0a`；原文 `docs/archive/25-live-collision.md`、`docs/archive/37-paired-replay.md`、`docs/archive/89-real-step.md`。
- **档位**：逐位（③ 的 `0x3c2a0a` 修复项）/ 观测（①② 的端到端残差）。
- **否证**：`89` 那篇的 §5–§29 推理**全部作废**，不要引用。

## 24. 逐轮归因日志（第 24–43 节）—— 已整体搬入 archive，这里只留索引

- **结论**：原第 24–43 节（20 节 / 4,211 行）**内容未改、节号不变**地放在 `docs/archive/155-round-log.md`；那里每个数字都带轮次日期，是**当轮读数、不是现行基线**。四段索引：`155` §24–§28＝整局对拍剩余失败归因（**401 份回放**：`E1`/`Y`/`Y2`/`S`/`C` 桶、`pos_y` 的形状、`end_x` 取值点、多发批接线）；§29–§33＝「1074 / 1080」口径事故复核（1074 属 `batch_conv` 轴，`batch` 轴是 915）＋ `diffconv` 并回内核、求值器 unicorn 逐位、点数组填充者；§34–§38＝`fire` 路径补 `Mode`、frida 抓点数组、1 ulp 残差**不是**网络来源、带障碍对局实测、名字判据自检；§39–§43＝`fire` 轴口径变更（批内 ≥2 发走一次 `fire_batch`）、爆炸点表达式否证、`Ode` 停止判据逐指令同构、`C` 桶 14 批定位到函数边界、点数组每发两次逐位相同。
- **证据**：现行三轴数字只看 `fixtures/guardrails.json`（内容 647/647/637、种类序列 1075×3、死亡 366/385（收敛层 347/385）、挖洞 207/294、批数 1080）；逐例表见 `docs/archive/155-round-log.md`。
- **档位**：观测（索引本身）。

## 25. 「(文本, 常数) 折叠复算」跑完全部 407 批：**回放自身不自洽成立 — 407 / 407**

- **结论**：判据写死在这里（不许在报告里改口径）—— 逐发、**逐位**（`f64::to_bits`）：用**回放自己**给出的量复算，得不到回放**自己**的 `pos_y` ⇒ **不自洽**，差 1 ulp 也算。用量全部来自报文、一条都不来自我方实现：文本＝`FunctionInfo.function`（原文）、常数＝`FunctionInfo.corrected_function` 里**原文之后的后缀**（如 `" + 1.916"`，逐字节切）、`pos_x`/`pos_y`＝同批 `EffectInfo(ExplosionEffect)`、起点/朝向＝`FunctionPoints.start_x/start_y` + `TeamInfo`（`Team2` ⇒ `flip`）。
- **结论（判决）**：**「回放自身不自洽」成立 407 / 407 批**，但两条支柱**档位不同**：**轴 A（值级）262 批逐位**（`pos_y` 复算不出）、**轴 B（`pos_x ≠ end_x`）218 批只到观测/推断**、交集 73。计天花板时 A 档只取"值级互斥且 `pos_x == end_x`"的 **211 批**，只被 B 覆盖的 145 批降为"机制已定位、修法未验证"。准确措辞是"回放记的 `y` **不是用报文里那条 `corrected_function`** 采样出来的输出"。
- **证据（正对照 + 分桶）**：内容命中的 **647 批 / 684 发全跑** ⇒ 命中 647 · 不自洽 0 · 其它 37（判据在"对的批"上零误报）；`Normal` 188 批：命中 55 · 不自洽 133 · 其它 0；`DiffEq` 219 批：命中 0 · 不自洽 129 · 其它 90（混杂项见 §27）。真二进制侧：unicorn 直调 `0x4ed670`（解析器）+ `0x4eb9d0`（求值器），**我方 `eval` 与真二进制 90/90 逐位相同**，而真二进制在这些残差批上**同样复现不出**回放的 `pos_y`（21/46 不等、全部落在 ±3 ulp）。
- **证据（工具）**：`examples/residual_fold.rs` + `tools/residual_fold.py` 一条命令跑完 1080 批 / 1290 发（Normal 740 / DiffEq 550）；真二进制求值另用 `tools/eval_oracle.py`。
  ```bash
  cargo run --release --offline -q --example residual_fold -- --dir $R --json fold.jsonl
  python3 tools/residual_fold.py --fold fold.jsonl --attrib b.jsonl --table table.tsv
  ```
- **证据（另两处）**：`C` 桶那 14 批（**不在 407 里**）缺的是**喂给 `0x3c5f70` 的那个 `Point`**（见 §42）；解析器/求值器的源文件归属＝`src/math_function.rs`，本节新增的回归锁是 `tests/residual_fold.rs`；A/B 两轴的量化写在 `docs/00-status.md` §1.3。
- **档位**：A 轴 **逐位**；B 轴 **观测/推断**（两档分开标，不许合并成一个"N 批逐位"）。
- **独立复核（不复用 `tools/` 的读取器与复算器）**：A **262** / B **218（229 发）** / ∩ **73** / ∪ **407** / 漏 **0**
  全部逐位复现；正对照把内容命中的 **647 批全跑 → 0 批不自洽**（610 纯命中 + 37 含"炮口点"退化发）。
  两条**口径裁决**：① A 轴必须用 `parse(corrected_function)`（按 §25.1 **表头**"原文之后逐字节切常数"只到
  **406（漏 1 批）**——回放会给没闭合的 `(` 补括号，切出来的不是浮点数）；② 复核路径不能照抄父仓库 oracle 的解析器
  （它在**无主 `)`** 上截断，语料里 8 发，会把 2 批内容命中判成"不自洽"）—— 见 §187。
- **否证**：① ~~"折叠发生在 3 位小数打印那一步"是这 407 批的机制~~ —— 把常数换成**全精度**（不经 3 位小数打印）再算，`Y` 桶只命中 **1 / 229**；② 任务书说"DiffEq/Ode 那 114 发是空白"，实测是 **124 批 / 135 发**（`Y` 桶）；③ 本节开头的快照份数实测 **401 份**（不是 403），批数 1080 / 发数 1290 不变。
- **未知**：`pos` 与 `end_x` 为什么不是同一个点（两种形态、两个方向）—— 机制到 §28 才定位。本节我方 `src/` **零改动**：没找到可落地的一处真错。唯一能推翻本判决的是"token 常数 +1 ulp"那条线（1 ulp 级的 189 批正是它的靶子）。

## 26. 开火那一刻喂进 `calculate_function` 的 token 列表**就是** `parse(corrected_function)`：两种表示够用

- **结论**：抓到 **4 发 / 8 次 `calculate_function` 入口**（每发 2 次：`gw+3c30c7` 与 `gw+3e2d3b`），**同发两次拿到的 token 列表逐字节相同 4/4**；探针抓到的"喂进解析器的那串文本"与**同一局回放**里 `FunctionInfo.corrected_function` 的 UTF-8 **逐字节相同 4/4**（memcmp，不是"看起来一样"），原文 `FunctionInfo.function` 就是这串文本的前缀。**没有"第三种形态"**（三种候选逐条否证）。
- **结论（常量位模式）**：采样器吃到的是**印出来的 3 位小数** —— `10.938`（bits `c74b378941e02540`），**不是**全精度 `10.9375129828388`（bits `72bca1b301e02540` = 这一发的 `start_y`）⇒ §25 的"折叠在 3 位小数打印"这一步**逐位坐实**。位模式对齐：抓到的 `x0/y0` = 回放 `FunctionPoints.start_x/start_y` **4/4**；`pos_read` 末点 = 回放 `EffectInfo(Explosion)` **2/2**。
- **证据（签名逐条指令读出）**：`0x3c2530` `calculate_function` = `(sret:rdi, tokens:&Vec<Token>:rsi, flip:edx, mode:ecx, x0:xmm0, y0:xmm1, step:xmm2)` —— `0x3c254c mov %rsi,%r14`、`0x3c2541 mov %ecx,%r15d`、`0x3c254a mov %edx,%ebp`、`0x3c2544/0x3c254f/0x3c2555` 三条把 `x0/y0/step` 落栈；体内 **6 处 `call 0x4eb9d0` 全部 `mov %r14,%rdi`** ⇒ 采样器把自己的 `rsi`（token Vec）原样喂给求值器；`0x4ed670` `MathFunction::new`（解析器，槽 `0x9bacf8` 的目标）= `(sret:rdi=&mut Vec<Token>, text:&String:rsi)` —— `0x4ed687 mov 0x8(%rsi),%r15`（ptr）+ `0x4ed68b mov 0x10(%rsi),%rdx`（len）⇒ **24 字节的 `String`**，不是 `&str`（随后一段 SSE 把文本转小写 `paddb/pminub/pcmpeqb`）；`0x3c5f70` `calculate_function_offset_str` = `(sret:rdi=&mut String, text, len, pt:&(x0,y0):rcx, flip:r8d)` —— `0x3c6003 movsd (%r14),%xmm0` = `x0`、`0x3c602f movsd 0x8(%r14),%xmm1` = `y0`、`0x3c6055..` 造 `" -"`/`" +"`（`movw $0x2d20` / `$0x2b20`）、`0x3c6189 mov %rbx,0x10(%r13)` 把长度写回 sret。另挂五个点：`0x3c5ffd`（在 offset_str 体内）、`0x455ed8`、`0x455f4e`（设函数）、`0x51ba93`、`0x51beff`。
- **证据（复跑）**：`.reference/venv/bin/python tools/frida_point_array.py --attach --tokens …`（探针 `tools/frida_point_array.js`，用法见 `tools/frida_point_array.README.md`）；样本 `fixtures/frida_token_at_fire_sample.jsonl`、复算器 `examples/residual_fold.rs`；数据布局（`Vec<Token>` = 16 B/token、`{cap@+0, ptr@+8, len@+0x10}`、token = `{tag: u64, value: f64}`）与 `docs/03` §1 一致；"命中点 ≠ 末点"与 `docs/120` §0 第 2 条（"士兵不进掩膜"）一致；真二进制重解析对拍用 `EMU=.reference/analysis-repo .reference/venv/bin/python tools/frida_point_array.py --tokens-report … --oracle 1` ⇒ unicorn 直调 `0x4ed670`，16 B/token 逐字节（含常量的 f64 位模式）**4/4 相同**。harness 侧屏幕：`Xvfb :97 -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`。
- **档位**：**逐位**（memcmp 相等 + 位模式相等）；"没有第三种形态"＝**观测**。
- **否证**：~~喂进去的文本会不会先过一遍 `to_text`（`0x4ec160`）规范化~~ —— **不是**：喂进去的是**原文原样 + 后缀**（`-1.27791*x-0.09694 - 0.000`、`sin(x)+3 - 10.408`），原文一个字符都没被重写。
- **口径更正**（与 §25 有关、不改判决）：`corrected_function ≠ function + 后缀` 在语料 1291 发里有 **588 发**（A/B/C/D/E 五类），所以"原文之后逐字节切出来的一定是常数"**对 588/1291 不成立**；但判据本体解析**整串**，判决不受影响。DiffEq 局"不做修正"目前只有语料形状（B 类 550 条）支持，属**推断**（§27 补上了运行时样本）。

## 27. `DiffEq`（`Mode::Ode`）局的**运行时**样本：11 发 / 22 次采样器调用，我方 Ode 积分**逐位一致**

- **结论**：**Ode 局这样造**：战役第 16 关就是 `func=1`（DiffEq）—— 把 `user://campaign.save` 预写成 `level_20` 解锁 21 关 → 主菜单 `Campaign` → 关卡网格第 16 个节点 `(691,751)` → 弹窗 `Start` `(1072,1009)`；UI 自证：弹窗显示 `dy/dx =` 图标、对局里输入框标签是 **`dy/dx =`**（不是 `f(x) =`）。抓到 **11 发**（22 次采样器调用 / 11 次 `pos_read`）。
- **结论（mode 可直读）**：`0x3c2530` 的第 4 个整型入参 `ecx` **就是** mode（`0=Normal / 1=Ode`），22 次调用**全读到 1**（不是靠"曲线像不像积分"猜）；`0x3c25f5 test %r15b,%r15b` 把 `Normal` 分去 `0x3c2923`、`Ode` 走 `0x3c25fe` 那套二分循环。
- **结论（不加修正常数）**：`DiffEq` 局喂进采样器的 token 流**就是玩家输入原样**（`y` ⇒ 只 1 个 `VarY`；`0` ⇒ 只 1 个 `Const(0.0)`），**没有** `Normal` 局那个尾随常数 token；回放侧 550 发 `DiffEq` 的 `c_suffix` **550/550 为空**（`Normal` 740/740 非空）—— 两侧一致。
- **结论（报文读的点）**：`pos_read` 的 16 字节 `pos` 与采样器返回数组的**最后一点逐位相同 11/11**，而这 16 字节就是 `0x472865 movdqu -0x10(%rdx,%rcx,1)` 装进 `xmm0` 的东西 ⇒ **指令层面它就是 `pts[n-1]`**。
- **结论（我方 Ode 积分）**：拿真机抓到的 `(tokens, x0, y0, step, flip, mode)` 喂内核 `graphwar_path_calculator::calculate(..., Mode::Ode)`，**22/22 次调用的整条点数组（16·n 字节）与真机逐位相同**，`n ∈ {941, 4137, 4434, 4943, 4783, 4323, 2066, 957, 947, 789}` 全部同长。
- **证据（入口指令 + 关卡模式字节）**：入口 `0x3c2544 movsd %xmm2,0x60(%rsp)`（step，后面 `200.0/step` 用的就是它）、`0x3c254f movapd %xmm1,0x20(%rsp)`（y0）、`0x3c254a mov %edx,%ebp`（flip，`0x3c25a4 test %bpl,%bpl` ⇒ `0x3c25b5 xorpd` 翻号）；第 16 关的模式四字节 = `0x05030001` ⇒ `func=1`（见 `docs/10-campaign.md` §4：每关分支 `mov dword [rsp+0x58], imm32`，21 条全解出；`func=1` **恰好**是第 16–20 关，与关卡描述原文 5/5 一致）。
- **证据（工具/样本/复跑）**：`tools/frida_ode_probe.py --attach …` / `--extract <ode.jsonl> --label ode_l16 …`、`--attach --no-clicks --tail 900`；样本 `fixtures/frida_ode_sample.jsonl`；探针两件套 `tools/frida_ode_probe.js` + `tools/frida_ode_probe.py`；复算 `cargo run --release --offline -q --example ode_array_check -- --raw <…>/ode.jsonl --json repro.json`（`examples/ode_array_check.rs`）；ulp 实验 `cargo run --release --offline -q --example ode_ulp_probe -- --fold fold.jsonl --k 3`（`examples/ode_ulp_probe.rs`）；被测内核在 `src/graphwar_path_calculator.rs`，步长口径见 `docs/04`。`Xvfb :92 -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`。
- **档位**：**逐位**（⑥ 积分对拍）/ **观测**（①②③④⑤）/ **推断**（⑦⑧ 机制）。
- **推导的边界（负结论）**："我方积分先跑偏"这一支在这 11 发上**被否**（上面 22/22），但**不能**推到那 219 批 `DiffEq` 残差：那 100 发"`pos_x` 不在我方网格上"里，**82/100 的 `pos_x` 与我方积分出的最后一点只差 ≤3 ulp**、**100/100 的 `pos_x` ≠ `end_x`**（而 450 发"命中"的 **450/450 相等**）⇒ 那一桶与"报文自己两个字段不一致"强相关。**"起点差 1 ulp"也不是那 100 发的原因**：把起点两个分量分别挪 ±1..3 ulp 再积分，只有 **20/100** 能让 `pos_x` 落回网格（全在 `x0` 上：`+1` 10 发、`-1` 2、`-2` 4、`-3` 4；挪 `y0` 一个都不中），**80 发仍不中**。
- **未知**：① 那 100 发 `pos_x ≠ end_x` 的机制（`DiffEq` 局两条数组摘要**不同 11/11** ⇒ `Normal` 局看到的"37/37 逐位相同"在 `DiffEq` 上**不成立**，要同时抓 `FunctionPoints` 装配处才解得开）；② **起点那 1 ulp 的来源未知**（11 发差在 `x0`、独立复跑那 1 发差在 `y0`）；③ 同一发里求值器 `0x4eb9d0` 的第二个参数 `y`（`xmm1`）取到**多个不同值**（第 2 发抓到），与"队列项同一指针有两个长度"（`+0x10` = `n`、`+0x18` = 230）的关系未定。
- **两个工具坑（不写下来还会踩）**：① 探针用 `context.ecx`/`context.edx` 取 mode/flip —— frida 的 `CpuContext` **只有 64 位寄存器名**，`ecx` 是 `undefined` ⇒ `Cannot read properties of undefined`，于是出现"数组读到了、入参全空"的半残行（`mode=None`）；正确读法是 `context.rcx` / `context.rdx` 再 `& 0xff`；② 读函数指针槽 `0x9bac98` 时把**整条 32 个十六进制字符**一起反序 ⇒ 槽里两个 qword 被混成一个指针（`target = ffffffffffffffff`），必须只反**前 16 个字符**（`raw.substr(0,16)`），这样 `target_rva = gw+0x3c2530`。另：队列项里同一个指针有**两个长度**（`+0x10` = `n`、`+0x18` = 230），`r15d` 读到的是 `0xe6` = 230 ⇒ 取 `n` 必须读 `+0x10`。

## 28. `FunctionPoints.end_x` 的真身：`0x4569b8` 的 `pts[len-1].x`，但它是**开火那一刻从一份副本**读的

- **结论**：`end_x` 在 `0x4569b8`（fn `0x456810`，`[0x456810,0x456b75)`，`fixtures/module_funcs.tsv` 归属 **`graphwar_function_manager.rs`**）读：`movq -0x10(%rcx,%rax,1),%xmm0`（`rcx` = `Vec` 的 ptr、`rax` = `len·16`）⇒ **`pts[len-1].x`**；同处 `0x4569be movdqu (%rcx),%xmm1` = **`pts[0]`** ⇒ 报文 `start_x/start_y`；`0x4569ce mov %r15d,0x30(%rsp)` = `owner_id`（u32）。`pos_x` 在 `0x472865`（`execute_results`）读：`movdqu -0x10(%rdx,%rcx,1)` = **队列项那块数组**的 `pts[n-1]`（与 §27 同一条指令）。
- **结论（关键）**：**两处不是同一次读** —— **不同对象**（开火那一刻的一份**副本** vs 结算时**队列里那块**）、**不同时刻**（相差 1.2 s / 16 s 不等）、但**下标相同**（都是 `len-1`，12/12 都定位到最后一个点）。
- **证据（装配点两个）**：`0x471a88`（`graphwar_game_state_manager.rs` 侧，喂**副本**：`mov %r12,0xb8(%rsp) / mov %r14,0xc0(%rsp) / mov %r12,0xc8(%rsp)` 拼的三元组；与 `gw+3c30c7` 那条**逐字节相同、指针不同**，12/12 `same_bytes=true`+`same_ptr=false`）；`0x3e44d4`（**`graphwar_target_manager.rs`**（fn `0x3e2830`）侧，喂它自己那次 `calculate_function`（调用点 `0x3e2d35`，返回 `gw+3e2d3b`）的返回值，**同一个指针** 12/12 `same_ptr=true`）。**报文里上线的那个是前者**（12/12）。
- **证据（判别式 37 的独立核对）**：事件枚举 → JSON 的派发器 `0x504640` 用 `0x1c48d0` 的 62 项 int32 跳表（`movslq (%rdx,%rcx,4)` + `add` + `jmp *%rcx`），**第 37 项 = `0x5046c9` → jmp `0x50eb20`**；字段名位置 `FunctionPoints`@`0x1c55e9`/14、`start_x`@`0x1c506b`/7、`start_y`@`0x1c5072`/7、`end_x`@`0x1c5079`/5、`owner_id`@`0x19f6c8`/8；结构体偏移依次 `%r14` / `0x8(%r14)` / `0x10(%r14)` / `0x18(%r14)`。
- **证据（`0x456810` 的完整 payload 装配，objdump 原文，`base+RVA`）**：`4568f1 cmp -0x78(%r14,%rbp,1),%r15d`（命中记录）；`45697f lea 0x1(%r8),%rax`（`r8 = 0x7fff…ff`，即 `0x7fffffffffffffff`）；`4569c2 movdqu %xmm1,0x18(%rsp)`（payload+0x00/+0x08）；`4569c8 movq %xmm0,0x28(%rsp)`（payload+0x10 = `end_x`）；`4569d3 lea 0x26(%r8),%rax` ⇒ `0x8000000000000025`（判别式 37）；`4569e1 call *0x9bac80(%rip)`（入队/派发）。
- **证据（那 100 发里谁不是"这次读"）**：判据＝把 `end_x`、`pos_x` 分别与"用报文自己记的起点复算出的末点 x"**逐位**比（`residual_fold` 现成字段）。`DiffEq` 550 发：**`pos_x` 一次都不逐位相等**（0/100；82/100 只差 1–3 ulp），**`end_x` 有 35/100 逐位相等**；而 450 发"命中"里**两者都是 359/450 逐位相等** ⇒ **`pos_x` 是那个不属于"这条曲线末点"的字段**。差的是"一个采样步"还是"末几位"：两装配点的数组**起点差 1 ulp**，末点 x 在 **2/12 发**里正好差**一个采样步**（`0.00875` / `0.0075`），其余 10 发**逐位相同**；语料那 100 发里 **56 发 ≤0.02（一步）· 44 发 <1e-12（末几位）** ⇒ 两种形状同源。
- **证据（复跑/样本）**：`cargo run --release --offline -q --example residual_fold -- --dir $R --json fold.jsonl`（1290 发 = Normal 740 / DiffEq 550）；样本 `fixtures/frida_endx_sample.jsonl`（探针 `tools/frida_point_array.py` + `tools/frida_point_array.js`）；`Xvfb :117 -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`。
- **档位**：①③④⑤ **观测**（含指令语义）；⑥ **观测（语料）+ 推断（机制）**；⑦ **观测**。
- **未知**：本节 12 发里 `end_x == pos_x` **12/12 逐位**，即那 100 发的不一致**没被复现**；"结算那一刻队列里装的是**另一条**数组"这一步**没有被直接观测到**（推断）。

## 29. `DiffEq` 的三条**边界**：点数预算用尽 / 二分 100 次不收敛 / 有障碍

- **结论**：三条边界都变成了**运行时事实**（不是"看最后一个点像什么"）：①**点数预算用尽**抓到了 —— `20*cos(40*x)-2*y` 一发，采样器两次调用都返回 **`n = 20001`**，收尾 `count = 20000 = budget`；②**二分 100 次不收敛**抓到 2 发（另加 1 发复跑）—— `sqrt(0-y)`（`n=1`，第一步就出不去）与 `sqrt(24-x)/20-y/5`（`n=4707`，撞在 `x=24` 的 NaN 墙上），判据是收尾 `count < budget` 且**接受路径没有任何出口**；③**有障碍的 `Ode`** —— 采样器**不认识**障碍（照旧一路采到 `|x|>25`，`n=5098`），**截断发生在采样器之外**：`execute_results` 读到**还是同一块缓冲**，但长度被改成 **1528**（`same_ptr=true / same_len=false`），`pos = pts[1527]`。
- **结论（保留哪些点）**：预算用尽时保留 **20001 个** ＝ 首点 1 + **被接受的 20000 个**（`(200/0.01) as i32 = 20000`），最后一点就是第 20000 个被接受的点、`pos = pts[20000]`。
- **结论（我方停判据）**：把每发的 `(tokens, x0, y0, step, flip, mode)` 原样喂 `calculate(..., Mode::Ode)`，**22/22 次采样器调用整条数组逐位相同**（L16 8/8、L17 6/6、另一局复跑 8/8），`n` 全部同长（含 `n=20001` 与 `n=1`）。
- **证据（指令级判据）**：`0x3c2530` 的 `Ode` 分支从 **`0x3c25fe`** 起（`0x3c25f5 test %r15b,%r15b` 分出 `Normal` 走 `0x3c2923`）；**接受路径入口 `0x3c2840`**（`0x3c27f2 ja` 即 `0.001 > |chord-step|` 成立才进，一个点一次），进去后按 `ucomisd px,cand_y`+`jp` → `ucomisd 25.0,|mid|`+`ja` → `ucomisd 15.0,|cand_y|`+`ja` 的顺序查 NaN / OverX / OverY；**公共收尾 `0x3c2b5d`**（所有出口 + 正常结束都跳这里，1 次调用只进 1 次）—— `count == budget` ⇒ 预算用尽，`count < budget` 且接受路径没记过停因 ⇒ 不收敛。帧里两个值：`mid @ rsp+0x80`（`0x3c26a1` 写入）、`cand_y @ rsp+0x50`（`0x3c27bc` 写入），`0x3c2871`/`0x3c2860` 把它们装进 `xmm0/xmm1` 再 `ucomisd`。数组**开头**已放首点（`0x3c258d`/`0x3c2596` 写入）⇒ `n = 1 + 20000`；收尾 `count(r12d) == budget(r13d) == 20000`，`0x3c2915 cmp` + `0x3c2918 jne` 不跳。
- **档位**：①②**观测**（停因）/ **逐位**（数组同长同字节）；③**观测**；⑤**逐位**；⑥**观测 + 指令论证**。
- **否证**：① ~~上一轮把 `sqrt(0-y)` 那发记成"NaN 停因"~~ —— **不对**：真机停因是**二分 100 次不收敛**，且 `0x3c2881` 那条 `jp`（NaN 出口）在 `Ode` 下**进不去**（`|chord-step|<0.001` 先要求 chord 有限 ⇒ `cand_y` 不可能 NaN），**全程 0 次命中**；`ucomisd` 无序 ⇒ `ja` 不成立 ⇒ 走**不收敛**那一支（`0x3c27f4` 的 `cmpunordsd` 把它送去 `hi=mid`）。② ~~"有障碍时原地改 `Vec` 的 len"~~ 说法**不准确** —— 真正被改的是**结果项**（`item` = `{kind, ptr, len@+0x10, owner}` 的 `0x20` 字节记录）的长度字，写入者 `gw+0x3c3bf7`（`mov %r10,0x10(%r14)`），而 `0x472865 movdqu -0x10(%rdx,%rcx,1)` 读的仍是**同一块**缓冲（详见 §30）。
- **探针陷阱**：`0x3c2835`（`jmp 0x3c2b5d`，`hi=mid` 把 `ebx=100` 用完）、`0x3c2679`（`je 0x3c2b5d`，`lo=mid` 用完）、`0x3c291e`（`jmp 0x3c2b5d`，`cmp %r13d,%r12d` 相等；`r12` = 接受点数、`r13` = `(200/step) as i32`）这三处**不能挂无条件 `jmp`**，否则停因写错（逐轮命中太密）。
- **证据（工具/样本/复跑）**：`tools/frida_ode_edge.py --attach --display 127.0.0.1:95 …` / `--extract <abs>/g.jsonl --label l16_edge …`；样本 `fixtures/frida_ode_edge_l16.jsonl`、`fixtures/frida_ode_edge_l17.jsonl`；探针两件套 `tools/frida_ode_edge.js` + `tools/frida_ode_edge.py`；复算 `cargo run --release --offline -q --example ode_array_check -- --raw <abs>/g.jsonl --json <abs>/rg.json`（`examples/ode_array_check.rs`）；停因追踪 `examples/ode_stop_trace`；步长/早停背景见 `docs/04-path-sampling.md`。`Xvfb :95 -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`。

## 30. 两装配点**同一发里的读数**与"`n` 是被谁改小的"：写入者是 `gw+3c3bf7`（`mov %r10,0x10(%r14)`）

- **结论**：**`n` 是被 `gw+0x3c3bf7` 的 `mov %r10,0x10(%r14)` 改小的**（在 `GraphwarShotCalculator::calculate_shot_results` `[0x3c2bc0,0x3c5c4d)` 内）：`r14` = 结果 item 的地址、`r10 = [point_event+0x1c] + 1` = "第一个撞障碍的点下标 + 1"；守卫是 `cmp %r10,0x10(%r14)` / `jb`（**只在变小时写**）；实测两发 4404 → **2309**（`r10=0x905`）、4404 → **2364**（`r10=0x93c`）。
- **结论（改的不是 `Vec.len`）**：改的是**结果 item 里 `&[T]` 的长度字**（item = `{kind@+0, ptr@+8, len@+0x10, owner@+0x18}` 的 `0x20` 字节记录）；**点数组本身一个字节没动** —— 采样器的 4404 点仍在原地，`pos` 正是它的 `[2308]`。
- **结论（是故意截断）**：同一次运行里 `kind` 的 `0x1000`/`0x2000` 位 = "没撞 / 撞了障碍"（Level 0 那发 `kind=0x1000` 且 `len=n`；Level 17 撞障碍的 4 发 `kind=0x2000` 且 `len` 被夹小），夹小值 = "第一个障碍点下标 + 1"，与 `EffectInfo.pos` 的语义（弹道停在障碍上）一致。
- **证据（链路八步，每步都能逐发对上）**：① `calculate_shot_results`(`0x3c2bc0`) 里 `call *0x9bac98`（`0x3c30c1`，返回点 `gw+3c30c7`）→ 采样器返回 `{kind@0, ptr@+8, len@+0x10}`；`0x3c30d7`/`0x3c30e7` 把 ptr、len 存进 `[rsp+0x100]`/`[rsp+0x1a0]`；② `0x3c2d4f..0x3c2d89` push 成结果项（`+0x8 = [rsp+0x100]`、`+0x10 = [rsp+0x1a0]` = 采样器的 n；`src_push_len @0x3c2d77` 实测 push 时 `item+0x10 = 4404`）；③ ★ `0x3c3bf7`/`0x3c3c2c` 遍历"撞障碍的点事件"（kind `0x8000000000000000`、owner@`+0x18`、下标@`+0x1c`），按上面的守卫改写 `len`；④ `0x3c50d0..0x3c50eb` 把源 Vec 过滤拷进结果 Vec（item 的 `+0x10..+0x20` 原样搬）；⑤ `0x3c51a1..0x3c51ba` 把结果 Vec（cap/ptr/len）写回 sret，返回 `game_state_manager` 的 `0x471825`；⑥ `0x4718a1..0x4718b5` 把 sret 抄进 `self+0x30..0x48`（= `execute_results` 后面读的那个队列）；⑦ `0x471915` 起逐项处理：`malloc(len*16)` + memcpy（**副本**）→ `0x471a88` 调 `0x456810`（在 `0x4569b8` 处读 `pts[len-1].x` = `end_x`）；⑧ `0x472865`：`pos = item.ptr[item.len-1]`（原件）。
- **证据（复跑/样本）**：`tools/frida_point_array.py --diverge …`（探针 `tools/frida_point_array.js`），样本 `fixtures/frida_array_divergence_sample.jsonl`；`Xvfb :117 -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`。
- **档位**：②③ **观测 + 指令语义**（② 命中 4 次）；④ **观测 + 推断**（`kind` 位含义是推断：只观测到 2 个取值）；①⑤ **观测（负结论 + 正对照）**。
- **负结论 + 它的正对照**：**没抓到**"两装配点的读数真的分叉"（`end_x == pos_x` **10/10**，两条数组前 `len` 点逐字节相同 10/10）；但**抓到了装配点本身分叉**：`0x471a88`（喂副本）与 `0x3e44d4`（喂数组本身）在同一次运行里拿到的数组**不同** —— `prefix_diff` 分别 1519 / 2309 / 2309 点，`Level 20` 那发连 `len` 都差 1（3875 vs 3874）。**报文永远取 A**（10/10 `wire_end_x == ctor_A.last`）。
- **否证**：~~§29 的"原地改 `Vec` 的 len"~~ 应更正为"原地改**结果项**的长度字"。
- **未知（缺一条样本）**：那 100 发的 `pos_x ≠ end_x` **不是**这条链造的 —— 本节 10 发里 `end_x` 与 `pos` **永远读同一个 item**（`end_x` 取该 item 数组的副本、`pos` 读原件，而 item 的 `len` 在 `calculate_shot_results` 返回前已定稿）⇒ 结构上不会给出 §28 那种 1 ulp 差；要造出来必须让"副本"与"读"之间数组变了，或让报文取 B —— **没有一发的报文取 B**。

## 31. **`flip=1`** 与 **Level 18–20** 的运行时样本：6 发 Bot 的 `flip=1` + 7 发我方 `flip=0`，两条朝向的弹道都与我方实现**逐位相同**

- **结论**：**`flip=1` 靠"打 Bot"造** —— `flip` 由**队伍**决定（Team1 `x≤0` → 0；Team2 `x≥0` → 1）；战役里玩家恒为 Team1，所以**我方自己的发永远 `flip=0`**，而**有对手的关卡里 Bot 是 Team2** ⇒ 它开火的每一发采样器入口 `edx` 都是 **1**。在 **Level 18/19/20**（战役第 19/20/21 关，各有 1 个 Bot）+ **Level 5**（Normal 局、bot_0）按"等我方打完、等 Bot 出手"的节奏抓：Level 18 **6 发**（我方 3 + Bot 3）、Level 19 **3 发**（2+1）、Level 20 **4 发**（2+2），三关合计 13 发（`flip=1` 6 / `flip=0` 7），另有 17 发全样本里 `end_x == pos_x` **17/17** 逐位相等（§28 那 100 发不一致**没复现**）。
- **结论（`flip` 到底改变了什么，四条可指认的差异）**：① **采样方向** —— `flip=1` 的 `pts[0].x = x0 > 0`、`pts[n-1].x < 0`（x **递减**），`flip=0` 反过来（**13/13**）；② **报文的 `start_x` 是射手自己的 x**（`flip=1` 时为正），`owner_id` = 开火的那个士兵（**13/13**）；③ **整条点数组** —— `calculate(…, flip=true)` 与真机 **1801/1801 逐位相同**（Ode，其中 1787 次是 `flip=1`），把 `flip` **取反**只剩 **150/1801** 相同 ⇒ 正对照证明 `edx` 这个标志真在起作用；④ **Normal 局的修正常数** —— 判别发 **32/32** 命中 `c = y0 − f(flip ? −x0 : x0)`，取反 **0/32**。
- **结论（修正量的取号）**：与我方一致 —— Level 5 的 326 次采样器调用里，常数 token 与 `c = y0 − f(±x0)` 对上的有 **326/326**；其中**两种取号给出不同 `c`** 的 32 发判别发上，真机 `flip` **32/32**、取反 **0/32**。
- **结论（多士兵局谁的位置进报文）**：**射手自己的** —— `FunctionPoints.start_x/start_y` ＝ 那一发点数组的 `pts[0]`，与该次采样器入参 `x0/y0` **逐位相同 13/13**；`owner_id` = 开火的士兵 id（我方 230–233 / 敌方 234–237、240）。同一局我方 3 个士兵轮着开火 ⇒ 每发 `start_x` 不同（L19：`-21.81` / `-11.26`），**不是**队伍中心、也**不是**上一发的位置。
- **结论（关卡参数）**：三关都是 `func=1`（DiffEq）+ 散布式障碍（`min_count` 10/10/15）+ **我方 3/4/5 个士兵** + **0 个靶子** + **1 个 Bot**（难度档 3/3/4），与 `docs/10-campaign.md` §4 的表一致；队伍→`flip` 的映射见 `docs/archive/105-team-sides.md`。
- **结论（有障碍时）**：与 §27/§30 同一件事 —— **采样器不认障碍**（照旧采到 `|x|>25`），**截断发生在采样器之外**（同一条缓冲、长度字被原地改小）；13 发里 **6 发** `report_n < calc_n`（例 L18 `n=2171 → 1985`、L19 `5958 → 819`）。
- **证据（钩子/工具/样本/复跑）**：停因断点默认关掉，换成 **`FunctionPoints` 装配处 `0x456810`** 与它的 **JSON 写入器 `0x50eb20`** 两组钩子；采样器仍是 `0x3c2530`（同一关同一个采样器，只有入口 `edx` 不同）。`tools/frida_flip_probe.py`（探针 `tools/frida_flip_probe.js`）抓样本 `fixtures/frida_flip_sample.jsonl` / `fixtures/frida_flip_normal_l05.jsonl`；复算 `cargo run --release --offline -q --example ode_array_check -- --raw <abs>/.run/l18.jsonl --json repro.json`、`cargo run --release --offline -q --example flip_branch_check -- --raw <abs>/.run/l18.jsonl …`（`examples/flip_branch_check.rs`；`ode_array_check` 源码在 `examples/ode_array_check.rs`）；`Xvfb :93 -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`（★ TCP + 独占 display）；`flip` 的赋值方在 `src/graphwar_turn_manager.rs` / `src/game.rs`。
- **档位**：①**观测**（关卡参数逐位见 `docs/10-campaign.md` §4；士兵数/敌方数来自截图）；③④**逐位**（③ 全精度；④ 真正打出去那一发只到 **3 位小数**）；⑥**观测**。
- **未知**：§28 那 100 发不一致的来源**仍然未知**（本节不碰）。

## 32. 假设空间整片扫描：H1–H5 共 29 档**一档也没超过 647**，而且**没有任何一批**从失败翻成命中

- **结论**：H1–H5 这条假设轴对 433 批失败**一条也解释不了** —— 29 档里最高是 `H4b`（= 647，且它与 `H0` **结构等价**），其余 27 档全部**低于**基线（最低 34）；29 档 × 1080 批 = 31320 次比对里，`fix`（基线失败→本档命中）**全是 0**，所有低于 647 的档**只破坏已有命中**。⇒ 这是**硬结论**，不是"没扫到更好的"。
- **证据（两个正对照）**：① 基线复现得出 **647 逐批完全一致**（286 份可读回放 / 1080 个结算批，与 `replay_attrib --drive fire` 的"结算批 1080；内容命中 647"同一数）；② `H0` 档把内核 `Match::fire_functions` 也跑一遍，**1290/1290 发**的 `Vec<(f64,f64)>` **逐位相同**（`to_bits` 比较、不是容差），发出去的 `corrected_function` **0/1080 批**有差异。
- **结论（433 批失败长什么样）**：前三位是 `Y`（爆炸点 y 末位差）**189**（43.6%）、`E1`（`end_x` 小差 ≤0.02 且爆炸点一致）**127**（29.3%）、`X`（爆炸点 x 末位差，回放自身 `pos_x ≠ end_x`）**91**（21.0%）—— **94% 的失败是 ≤0.02（多数 ≤1e-9）的数值末位差**，不是"取错了哪一点"。分桶工具 `tools/bit_exact_attrib.py`。
- **证据（复跑，逐条可复现本节每个数）**：
  ```bash
  cargo build --release --offline --example hypothesis_sweep
  python3 tools/hypothesis_sweep_par.py --bin $B --dir $R --out out/par
  python3 tools/hypothesis_sweep_agg.py --dir out/par --tsv fixtures/hypothesis_sweep.tsv
  ```
  表在 `fixtures/hypothesis_sweep.tsv`；实现 `examples/hypothesis_sweep.rs`（**不碰 `src/game.rs` / `src/graphwar_path_calculator.rs` 的三个接缝**，开关全住在对拍器里）；并行 `nproc = 32`（16C/32T）；**共享趟**带来 4 倍提速且不损失正确性。与 §28 的关系：本节把 `end_x`（`0x4569b8` 读**副本**的 `pts[len-1].x`）与 `pos`（队列那块的 `pts[n-1]`）当作两种取法去扫，全部为负。
- **档位**：**推断**（本节全部是"我方实现的假设对比"，不是真值；判据只有一条 —— **没改 `src/`**）。
- **未知/未覆盖**：假设轴之外的机制（`pos_x ≠ end_x` 本身）不归本节；`H4b` 与 `H0` 结构等价这一点说明这一族的表达能力上限就在这里。

## 33. 「老版本 replay」假设**被否**：新版本打的 replay 一样差 1 ulp，而**真二进制与我方一致**

- **结论**："**老版本 replay** 所以对不上"这条解释**不成立** —— 用户当场**新打了两把当前版本 AI 对决**（顺序回合 / 同时回合），新样本**一样对不上、形态一模一样**：`--drive fire --policy default` 跑这两份（14 个结算批）**内容命中 7 / 14**，失败 7 批里 **6 批是末位差**（例 `1794158844` 批#0：`pos_y` 我方 `-14.998302430429845` / 回放 `-14.998302430429844`，差 1 ulp）。
- **结论（决定性对照：用真二进制重跑这一发）**：拿 `1794158844` 批#0 的真值参数（`x0=-17.65943389522108`、`y0=8.046474981224986`、`flip=0`、`step=0.01`、修正量 `c=8.046`），把**修正后的 token 流**喂 `analysis/gwemu.py`（unicorn 直调真 `.so`，sha `9a538115…` = 录制这份 replay 的**同一个构建**）：真二进制 **8993** 点 / 末点 y `-14.998302430429845`（末位 `6d50`）= **我方实现 8993 / `-14.998302430429845` / `6d50`**；而**回放里记的**是 `-14.998302430429844`（`6d4f`）⇒ **我方与真二进制逐位相同、这一发没有真错**，是回放自己记的末位差 1 ulp。
- **证据（新样本身份，逐字节可核）**：`1794158844`（12,156 B）sha256 `2479d5f229151d70e2275706d0…`、`1794158991`（11,829 B）sha256 `79ea6898adc7c2a6c734620d8866fa1d…`；与既有文件列表 diff **只有这两个新增**（401 → 403，`comm -13` 结果唯一）；射手/朝向 `Team1 / FLIP 0` 与 `Team2 / FLIP 1`。复跑：`cargo run --release --offline -q --example replay_attrib -- --dir <新样本目录> --drive fire --policy default --json n2.jsonl`；真二进制复算用 `analysis/gwemu.py`（父仓库 `.venv`）；两把的**回合模式**用 `tools/replay_state.py --index N` 取每发的 `TICK`，一眼可分。
- **档位**：**逐位**（② 的三方对照）/ **观测**（① 命中数）。
- **对 §25 结论的影响**：**加强且换了说法** —— §25 的判决不再有"回放记错了输入"这个替代解释（见 §26），这里的形态是"回放记的末位差 1 ulp 而我方与真二进制一致"。**未知**：`pos_y` 的写入者 —— 采样器给的是 `…845`、报文里却是 `…844`，装配处（或坐标换算处）一定动了它，**该写入者到了 §37 才定位**。
- **作废/被推翻的记录（两条，别只读到被撤回的那条）**：① ~~"帧数 = 1 + 每回合发数"~~ **作废**（大混战发数 8+7+3+3 = 21、帧数 23，逐回合 −1/+1/+1/+1；三段那把发数 6、帧数 10 ⇒ 帧数**不等于** 1+发数，也**不能**拿"帧数 − 1"当发数量尺）—— 定不下来的原因：合并播 / 不可见弹道 / 收尾帧混在里面，而客户端那段动画的驱动逻辑（`play_screen_control` 只解出 324 行 UI 逻辑）还没复原；② ~~"大差只在多发"~~ **已被推翻** —— 全语料 1080 批里 116 个大差批中 **74.1% 是单发批**（见 §34）。
- **新线索（值得单独立项）**：`end_x` 差 **0.375**（不是 1 ulp）—— `1794158991` 批#1：我方 `7.001101170725498` / 回放 `7.376882420725504`，差值恰好是 **37.5 个步长（0.01）**，同批 `pos_x == end_x` ⇒ 这是"**停点选错了**"型、不是末位差，与 §24 索引里的 `E1` 类同源。

## 34. 「同时回合 ≥6 发整批崩」**不是串发**（交叉命中 0/89）：两个机制 —— **同批挖洞的可见顺序**（2 发，最大 0.3758）与 **`end_x` 比 `pos_x` 早一个采样点**（8/89）

- **结论**：**"报文取了别的发的数组"（重叠假设）不成立** —— 89 发 × 同批 8 条点列（含自己）逐点比对 `cross` = **0**，连"标量相等"的跨发配对（`end_x`/`pos_x` 两两比）也是 **0**；检测器正对照 **79/79** 通过（种进去的交叉全被抓到）。真正的两类原因是：**(b) 同批结算顺序 ⇒ 挖洞可见性（2 发）** 与 **(c) `end_x` 的取点比 `pos_x` 早一个采样点（8 发）**；此外还有"点预算用尽后的 1e-12 漂移"（1 发）与若干 1 ulp 类。
- **结论（两个大差是什么）**：① 那个 **0.3757825…** 不是"37.5 个步长"—— 它是**同一条弹道上差 166 个采样点**（k 5501 → 5667），步长是**弦长**（0.01），0.37578125 也不是 0.375；② 那个 **0.000234** 是 **`end_x` 比 `pos_x` 早一个采样点**（2.344e-4 = **0.0234 个采样步**，那一段几乎竖直，不是 23.4 步），全语料 **8/89** 发有这一形态。
- **结论（为什么停早 166 点）**：我方整批用**批开始那一刻的掩膜**；真值里**同批更早爆炸的那几发已经挖了洞**。只把 `249`（`start_tick` 25245）与 `258`（25205）两个洞加进掩膜，我方停点**逐位等于**回放（单变量实验）。
- **结论（≥6 发 8/8 全崩是怎么来的）**：判据是**整批全等**（all-or-nothing）⇒ 每多发一发就多一次"任一发有残差"的机会；两个机制本身只造成 **2 发**的停点差，**修好它也不会让这 8 批全过**（还有 4 批含 `end_x` 早一个采样点）。
- **证据（在同一发上读到的地址）**：`0x3c50d0`（拷贝源数组）/ `0x471a88`（读副本）/ `0x472865`（读原件）是 §30 那条链；"挖洞写掩膜"在 `Match` 侧的对应物是 `rasterize(…, 0xFF)`；样本与脚本 `fixtures/batch_cross_probe_55.tsv`、`examples/batch_cross_probe.rs`、`tools/batch_cross_driver.py`；掩膜/结算顺序的既有结论见 `docs/141` 与 `docs/06` §34 系列。
- **证据（复跑，逐条可复现本节每个数）**：
  ```bash
  cargo run --release --offline -q --example replay_attrib -- …
  cargo run --release --offline -q --example batch_cross_probe -- …
  python3 tools/batch_cross_driver.py --dir <语料> --jobs 16 --min-shots 6 --mask-mode arrival
  ```
- **档位**：**观测**（逐位 + 正对照）；`(b)` 的**机制解释是推断**（证据全在报文侧：掩膜模式阶梯 + 单变量洞实验），缺一条"挖洞时刻"的运行时直证；"顺序 = 爆炸时刻"同样**待证**（本语料没有"更晚爆炸那发挖的洞"这种发）。
- **否证（就地更正三处旧说法）**：① ~~§33 的"差恰好 37.5 个步长"~~ 是误读（见上，差 166 个采样点）；② ~~"同时回合 ≥6 发整批崩 = 串发"~~ 不成立（`cross` 0/89）；③ ~~48 号把"整批全崩"归给某单一机制~~ 不成立（两个机制各只解释一部分，且整批全等判据放大了失败率）。

## 35. 「每回合发数 ↔ 失败」在全语料 1080 批上**只有一半成立**：失败率随发数上升，但 `>1e-3` 大差 **74% 落在单发回合**

- **结论**：用**全语料 401 份 / 1080 个结算批**同口径复算（不是 26 批的样本），三个问题的答案：① **≥6 发确实显著更差**（失败率随发数上升）—— 相关成立，但**因果不支持**（这批数据在结构上就证不了因果）；② **"大差几乎只在 ≥N 发出现"对任何 N ≥ 2 都不成立** —— 单调下降；③ **顺序回合（每回合 1 发）里 >1e-3 的差确实存在（86 批）** ⇒ "差 = 多发造成的"这条解释**不成立**。
- **结论（推翻旧说）**：**116 个大差批里 74% 落在单发回合**；1 ulp 之外的整条弹道级误差与"多发"没有必然联系。
- **证据（复跑 + 并行口径）**：
  ```bash
  cargo build --release --offline --example replay_attrib
  python3 tools/shots_sweep.py --bin $CARGO_TARGET_DIR/release/examples/replay_attrib \
      --dir .reference/replays/gw2-replays-snapshot/replays --out <TMP> --jobs 16
  python3 tools/shots_vs_fail.py --json <TMP>/fire.jsonl --tsv fixtures/shots_vs_fail.tsv
  ```
  401 份按字节数 LPT 装 16 片 + 进程池，并与单进程整目录结果**逐行对拍**；表在 `fixtures/shots_vs_fail.tsv`。
- **档位**：**观测**（`replay_attrib --drive fire` 输出上的相关性统计，可原地复跑）；**不是因果**。
- **未知**：分布表里的总数与 `fixtures/guardrails.json` 有一处不一致（推测是把某份**未入库**的回放也算进去了）—— 标**未知**，谁手上有那份文件可以补。

## 36. 「打印-回代链」逐环节：**3 位小数常数 ↔ 全精度常数** 不是那 1 ulp 的来源

- **结论**：链有 **6 环** —— `c`(f64) → `{:.3}` 文本 → 拼串 → `parse` → token → `eval`，每环都能指到指令；**打印是四舍五入（半值取偶），不是截断**（`Y`+`X` 的 186 发带数字后缀样本：四舍五入 **186/186**、向零截断只有 **107/186**；647 命中批的 367 发是 **367/367** 对 **182/367**）；我方打印的串与回放里那串**逐字节相同 188/188**；我方 `parse`/`eval` 与真二进制 **372/372 token（tag + 常量位模式）相同、372/372 求值结果逐位相同**；把常数换成**全精度**立刻崩（`Y` 桶 94 发逐位命中 **26 → 1**、`X` 桶 **52 → 0**）⇒ **3 位小数这一步是对的、必须的**。
- **结论（那 1 ulp 不在链上）**：用**回放自己的** `corrected_function` 在**回放自己的** `pos_x` 处回代：`Y` 桶 94 发里 **26 发逐位命中、67 发恰好差 1 ulp、1 发差 >1e-3**；把 `x` 在 **±8 ulp** 内扫一遍仍有 **58/94 发**算不出回放的 `pos_y` ⇒ 差出在"回放数据自洽性"那一侧（与 §25/§37 同一条轴），本节把它从"3 位小数"这条假设上**摘干净**。**我方没找到真错，`src/` 零改动。**
- **结论（那 167 批 Ode）**：`Y` 124 + `X` 43 批是 **DiffEq 局**，`corrected_function == function` **184/184 发逐字节相同** ⇒ 这些批**链上根本没有常数**，"打印-回代"对它们不存在，其 1 ulp 只能来自 Ode 积分/几何那条轴（`E1`/`E2` 的邻居）。
- **证据（逐环指令）**：链的六环 = `c`(f64) → `{:.3}` 文本 → 拼串 → `parse` → token → `eval`；**环 1–5 全部住在 `0x3c5f70`（`calculate_function_offset_str`）体内**，环 6 的两个消费者是解析器 `0x4ed670` 与采样器 `0x3c2530`。环 1：`0x3c6003 movsd (%r14),%xmm0`（`x0`）、`0x3c6008`/`0x3c600d test %bpl,%bpl` + `xorpd 0x19e690`（符号位掩码 `0x8000000000000000`）、`0x3c602a call 0x4eb9d0`（求值器）；环 2：`0x3c602f movsd 0x8(%r14),%xmm1`（`y0`）→ `0x3c6035 subsd %xmm0,%xmm1`；环 3：`0x3c6043 ucomisd` + `jbe` 两支、`0x3c604d andpd 0x19c050`（= `0x7FFFFFFFFFFFFFFF`，清符号位 = `abs`），负支 `0x3c60bc movw $0x2d20`（`" -"`）+ `movb $0x20`（尾空格），正支 `0x3c6161 movw $0x2b20`（`" +"`）+ 尾空格；环 4：`0x3c6080` / `0x3c6125 call *0x9ba718` → **GOT 槽重定位到 `0x91ded0`**（= `<f64 as Display>::fmt`；原文写的 `0x92de20` 是 `Arguments` 里的 `fmt` 字段，**已更正**），实参 `Arguments{pieces=0x19f3c8, arg=&|c|}`；环 5：`0x461100`（`String::push_str` 一类追加）把原文接到后缀后，`sret` 长度写回见 `0x3c6189`；环 6：`0x4ed670`（GOT 槽 `0x9bacf8`，`.text` 里 5 处 RIP 相对调用，其中一处就在 `0x3c5ffd` —— **打印函数自己也要 parse** 才能算 `f`），采样器 `0x3c2530` 见 §26/§27。本节全按 **x86-64** 记（arm64 那套地址 `0x3b79a8` / `0x3b7c70` / `0x3b5374` 见 §25/§26）。
- **证据（两个手算可复核的反例）**：唯一 f64 结果是 `-11.318000000000001`（`0xc026a2d0e560418a`），回放记的是 `-11.318`（`0xc026a2d0e5604189` = 十进制 `-11.318` 的最近 f64），**差 1 ulp**。
- **证据（工具/复跑）**：`cargo run --release --offline -q --example print_roundtrip -- --dir $R --json /tmp/probe.jsonl` + `python3 tools/print_roundtrip.py --probe /tmp/probe.jsonl --attrib /tmp/fire.jsonl`（`--buckets PASS` 是正对照）；真二进制对拍 `cargo run --release --offline -q --example eval_oracle -- --dir $R --json /tmp/evalcases.jsonl` + `python3 tools/eval_oracle.py --cases /tmp/evalcases.jsonl`（unicorn 直调 `0x4ed670` / `0x4eb9d0`）；分桶 `python3 tools/bit_exact_attrib.py --json /tmp/fire.jsonl`；回归锁 `tests/print_roundtrip_chain.rs`；链的落地实现 `examples/print_roundtrip.rs`。
- **档位**：①②③④⑤⑧⑨ **逐位**；⑥ **逐位**（判据）/ **未知**（1 ulp 的根因）；⑦ 我方无错。
- **正对照**：647 个命中批的 381 发 Normal：回代 **358/381 逐位命中、0 发差 1 ulp**；303 发 Ode：**303/303 逐位命中** ⇒ 判据不只会说"不中"。

## 37. `EffectInfo.pos_y` 的写入者是 `gw+0x4729a0` 的 16 字节 `movdqu` —— **逐字节拷贝点数组末点**；回放里那个 `…844` 真二进制**产不出来**

- **结论**：`EffectInfo.pos_y` 的写入者全 `.text` **只有 2 条**：`gw+0x4729a0` 与 `gw+0x472e14`，都是 `movdqu [rsp+0x78],%xmm0`（**一条 16 字节指令同时写 `pos_x`@`+0x78` 与 `pos_y`@`+0x80`**），都在 `graphwar_effect_manager.rs` 的 fn `[0x472470, 0x473513)` 里 —— **没有任何一条指令对 y 做运算/换算/回代**。
- **结论（源是什么）**：站点 **A**（Explosion）：`xmm0 ← [rsp+0xf0]`（`0x472997`）`← 0x47286b` `← 0x472865 movdqu %xmm0,[%rdx+%rcx-0x10]` = **队列项点数组的 `pts[n-1]`**（§28/§30 同一条指令）；站点 **B**（Death/Spark/Ash）：`xmm0 ← [rsp+0xc0]@0x472e0b ← 0x472b49 ← 0x472b40 ← call 0x3c62b0` = `graphwar_plane_pos_manager.rs` 的点位表。**tag44 只有 2 个生产者**：`0x4729cc` / `0x472e43`（`movabs 0x7fff…ff` + `add 0x2d` 算出判别式 `0x800000000000002c`，再 `mov [rsp+0x70]`）；另两处 `movabs 0x800000000000002c`（`0x4bf09b`/`0x4e2dd4`）是**消费者**（紧跟 `cmp [rsi],rax`）。
- **结论（unicorn 产不出那个 `…844`）**：用回放自己的 `corrected_function`（真解析器 `0x4ed670`）+ `start` + `step=0.01` + `flip/mode` 跑真采样器 `0x3c2530`：**8993 点**，末点 `x` 与报文 `end_x` **逐位相同**，末点 `y = -14.998302430429845`（= 真求值器 `0x4eb9d0` 在该点 x 上的值，逐位），而报文 `pos_y` 比它**低 1 ulp**。⇒ 那个 y **不是"另一个 x 上求的值"**：`f'(末点 x) ≈ −96` ⇒ x 动 1 ulp、y 动 **~100 ulp**；把 `sin/cos/exp` 各扰 ±3 ulp（343 组）**没有一组**能产出回放值 ⇒（x,y）这一对**根本不在曲线上**。
- **结论（那个值从哪来）**：**不是这条写入路径**（写入是逐字节拷贝）。全语料（Normal 局、配对可信 **267 发**）里只有 **185 发（69.3%）** 的 `pos` 逐位落在报文自己那条曲线上；**34 发差 ±1~2 ulp**、48 发差更多。唯一的单 ulp 旋钮是**修正常数 `+ c.ddd` 的末位**（把它 +1 ulp 就**逐位**复现回放的 `…844`）⇒ 差异在**上游**（采样器吃的那串 token / 数组末点），**不在装配处** —— 这条后来由 §36（打印-回代）与 §40（三样同抓）接手。
- **证据（地址口径）**：本节地址一律 **vaddr**；`.text` 的 vaddr 比文件偏移大 `0x1000`（`.text` addr `0x37b940` / offset `0x37a940`），照 §28 的口径。
- **证据（其余读数，原件见删去的逐条表）**：`0x472942` `0x472db1` `0x4729b6` `0x4729be` `0x4729d1` `0x4729d6` `0x4729cc` `0x472e35` `0x472e43` `0x472e4d` `0x472e8b` `0x472a53` `0x472b40` `0x472b49` `0x472b7d` `0x472b7d` `0x472b40` `0x472874` `0x47286b` `0x472977` `0x47297`(同上) `0x4729a6` `0x4729ae` `0x472930` `0x472ffe` `0x441fd0` `0x4569d7` `0x3c2990` `0x3c2995` `0x3c2944` `0x3c2ac4` `0x3c3bf7` `0x3cb760` `0x5482a4` `0x547e2d` `0x9bac80` `0x3ff0000000000000` `0x1000` `0x7fff` `0x7fffffffffffffff`；结构体偏移/常量：`0x14` `0x18` `0x1c` `0x20` `0x26` `0x28` `0x2d` `0x48` `0x70` `0x78` `0x80` `0x84` `0x88` `0x8c` `0x90` `0xa8` `0xc0` `0xd0` `0xd8` `0xf0` `0xf8` `0x00` `0x08` `0x10` `0x1c48d0` `0x504640` `0x5046c9` `0x50476e` `0x50eb20` `0x50f990` `0x1c5646` `0x1c5813` `0x8000000000000000`。
- **证据（工具/样本）**：`tools/effect_info_pos.py`（扫写入者）、`tools/posy_unicorn.py`（unicorn 复现）、`tools/posy_trace.py` / `tools/posy_corpus.py` / `tools/posy_batches.py`（全语料位置判定）、`tools/gen_posy_fixture.py`；样本 `fixtures/effectinfo_posy_sample.jsonl`、`fixtures/frida_token_at_fire_sample.jsonl`；源码归属 `src/graphwar_effect_manager.rs`；tag 计数 `fixtures/tag_counts83.tsv`，事件/效果分类见 `docs/07`，`pos_y` 在状态里的地位见 `docs/00-status.md`。
- **档位**：①②④⑤ **观测 + 逐位**（指令语义 / unicorn 实验）；⑥ **观测 + 推断**（机制未定）。
- **未知（诚实清单）**：① 那个 `&Point`（喂给修正函数的点）的**生产者地址**仍未定；② `1782675099#0` / `1782927966#0` 的 NaN 子项没逐项拆（**推断**：原文在该点含未定义运算）；③ **`pos_y` 那 1 ulp 的触发条件未知** —— 不是"能复现只是找不到原因"，而是**复现不出来**。本节**没有**改 `src/`。

## 38. `corrected_function` 含 NaN：全语料 **30 批**、其中 **13 批**不符，全部是「喂给修正函数的那个 `Point.x` 差 1 ulp」—— 解析器 / 求值器 / 修正式**逐位无差**

- **结论**（原始读数照录）：含 NaN 的批 **30 批 / 10 份回放**（17 批**双方都** NaN ⇒ 我方 NaN 传播是对的；11 批只有回放 NaN；2 批只有我方 NaN）；**不符 13 批**（12 反向 + 1 同向），全部单发、全部在 `C` 桶；**NaN 进入点只有两个**：(a) 原文在起点就算出 NaN（17 发：`0/0`、`inf/inf`、`ln(负)`、负底分数幂、`tan(inf)`…）；(b) 修正常数 `c = y0 − f(±x0)` 是 NaN（13 发：`sin(u)/u` 在 `u=0` 处 `0/0`）；(c) 我方算 `c` 时产生 NaN 而真二进制没有 = **0 发**（已排除）。
- **结论（决定性三方对拍）**：真二进制喂**报文自己**的点 ⇒ **38/38 发与我方逐字节相同**（含那 13 批）⇒ 解析/求值/修正式**全对**；只把 `point.x` 挪 **1 ulp 向零** ⇒ **13/13 复现回放** ⇒ 差的是**调用方传进来的那个 `Point`**。
- **结论（该不该修）**：**不修** —— 这条 1 ulp 补丁 **14 发修好 / 7 发弄坏**（7 个定标点逐位反证）。
- **结论（NaN 之后的行为已复刻）**：原版 **28/28 发弹道退化成一个点**（`end_x == start_x`、爆炸点 == 射手位置，逐位）；我方 `c` 为 NaN 的 2 发同样退化 ⇒ **这条行为已经复刻**。
- **证据**：`0x4ed670`（解析器）/ `0x4eb9d0`（求值器）与真二进制逐位同（`analysis/emu.py` unicorn）；`0x3c5f70`（修正常数文本）的**调用者仍然未知** ⇒ 这 13 批**修不了**，只能如实记着。工具/样本：`tools/nan_batches.py`、`tools/nan_c_probe.py`、`examples/nan_export.rs`、`fixtures/nan_batches.tsv`；源码归属 `src/math_function.rs`。
- **档位**：**逐位**（三方对拍）/ **观测**（清单与分桶）/ **推断**（`1782675099#0`、`1782927966#0` 的 NaN 子项没拆）。
- **未知**：那个 `&Point` 的**生产者地址**是缺的证据（`0x3c5f70` 在 `.text` 里的调用者没找到）—— 这是本节唯一"修不了"的原因。

## 39. 「报文顺序 ≠ 结算顺序」**落地**：批内按到达序逐发挖洞，55 样本 63 发 **60/63 → 62/63**，三轴 **647/647/637 一位不退**

- **结论**：**S3 = 到达序 + 逐发挖洞**（§34 提的那条）落地：顺序做成六档 `SettleOrder` + `GW2_SETTLE_ORDER` 开关，一次扫 6 策略 × 3 轴 × 401 份（墙钟 **21.4 s**，CPU 231.9 s ≈ **10.8×**）。收益：55 样本 ≥6 发的 63 发停点复现 **60/63 → 62/63**、整批全复现 **20/23 → 22/23**、含 `>1e-3` 大差的批 **7 → 5**（条目 12 → 6）。**三轴一位没退**：`fire` 647 → 647、`batch` 647 → 647、`batch_conv` 637 → 637（1080 批），死亡 366/385、挖洞 207/294 全同。
- **结论（401 语料上的收益）**：`content_ok` **没变**（1080 批里 0 批翻面），但**只有 2 批**内部变了，且两批都是"大差条目变少" ⇒ 这条改法在这份语料上是**严格不变差**，收益体现在 55 那份样本上。
- **证据（矩阵与复跑）**：`tools/settle_order_sweep.py --dir $R --out /tmp/sweep65 --jobs 16` 出矩阵 `fixtures/settle_order_matrix_65.tsv`；落地后逐轴复跑 `GW2_SETTLE_ORDER=s3 cargo run --release --offline -q --example replay_attrib -- --dir $R --drive fire --policy default --json /tmp/f.jsonl`（`--drive batch` 同理）与 `GW2_SETTLE_ORDER=s3 cargo run --release --offline -q --example batch_conv -- --dir $R --policy strict`；样本侧 `cargo run --release --offline -q --example batch_cross_probe -- --dir $B --all --mask-mode arrival`。开关与实现落 `src/game.rs`（`SettleOrder` 六档 + `GW2_SETTLE_ORDER`），收敛层见 §34c。
- **档位**：①–⑤ **观测**（逐位，可复跑）；⑥ **推断**（机制解释**不是**直证，仍是 §34 的报文侧推断）。
- **正对照**：`1794158844`（顺序回合 10 发）停点 **10/10**、`end_x` 早一个采样点 **0/10**，六档全都是。
- **为什么选 S3 不选 S4/S6/S5**：S4 要用那个**推断的**速度常数（0.29 单位/tick）才能做"同 tick 内取整分桶"；S3 只需要"点列 + 该发的 `stop`"，**不需要速度常数**（收敛层第一遍解完就有）。
- **遗留**：报文装配仍是两份；不动点迭代仍没做；headless 没跑（`client/` 是禁区）。

## 40. 三样同抓：**同一次开火**里 ①采样器入口的 token ②`pts[n-1]` 的 16 字节 ③`EffectInfo` 的 JSON —— 常数 token 与真机印出来的 3 位小数**逐位相同**、数组**没被改过**、报文那个 `pos` **在曲线上**

- **结论**：三样都在**同一次开火**里抓到了（三局共 21 次 `calculate_function` 组、20 次 `execute_results`；`tok_fire` 21 行、`pos_read` 20 行、`eff_payload`/`eff_json` 各 20 行），三条判据各自能单独否证一种假设：
  ① **常数 token vs 真机自己印出来的那 3 位小数**（`0x3c5f70` 的返回值）⇒ **逐位相同 21/21（0 ulp）**；印出来的 `{:.3}` vs 全精度 `c = y0 − f(∓x0)`（真求值器 `0x4eb9d0` 算）⇒ 四舍五入 **20/20**、`abs(printed) − abs(c_full)` 落在 **4.5e-5 … 4.8e-4**（3 位小数的**半格**量级，**不是** 1 ulp）。
  ② **那 16 字节 vs 采样器自己产出的末点** ⇒ 进程内 `diffPoints = 0`（20/20），用**同一份 token** 在 unicorn 里重跑真采样器 `len` 与末点**逐位相同 20/20**；vs ③ 载荷/JSON 文本 **逐字节相同 20/20**。
  ③ **报文那个 `pos` 在不在曲线上** ⇒ 真求值器 `f(pos_x)` 与 `pos_y` **逐位相同 20/20（0 ulp）**、`pos_x == FunctionPoints.end_x` **20/20**。
- **结论（两条假设被否）**：判 **"常数末位差"⇒ 否** —— 真机喂给采样器的常数**就是印出来的那 3 位小数**（既不是全精度 `c`，也不是 ±1 ulp 变体）⇒ 回放文本 `parse` 回去拿到的常数与真机**逐位相同**，"打印/回代丢掉 1 ulp"在**人打的那一侧不成立**；判 **"数组被改过"⇒ 否**（限"采样器返回 → 报文装配"这一段）—— `0x472865` 读到的那 16 字节与采样器返回的那条数组**逐点逐字节相同**、与队列项是**同一块缓冲**（`same_ptr`），**没有**任何样本出现 `len` 被夹小（20/20 `n` 与采样长度相等）。
- **证据（三样各在哪）**：采样器 `0x3c2530`、解析器 `0x4ed670`、求值器 `0x4eb9d0`、修正常数文本 `0x3c5f70`；`pos_y` 的两个写入者 `0x4729a0` / `0x472e14`（`movdqu [rsp+0x78],%xmm0`，一条指令同时写 `pos_x`@`+0x78` 与 `pos_y`@`+0x80`）、源 `0x47286b` `← 0x472865`；tag44 生产者 `0x4729cc`（`movabs 0x7fff…ff` + `add 0x2d` ⇒ 判别式 `0x800000000000002c`）、`0x4729b6`/`0x4729be`/`0x4729c8`/`0x4729d1`/`0x4729d6`、`0x4729a6`/`0x4729ae`、`0x472859`/`0x47285c`、`0x472e4d`、`0x472930`（`movdqu` 之前装 `pos` 的那一段）、`0x9bac80`（入队/派发）、`0x50f990`（JSON 文本）；事件枚举→JSON 派发 `0x504640` + 跳表 `0x1c48d0`（第 37 项 `0x5046c9` → `0x50eb20`）、`0x50476e`、`0x1c5646`、`0x1c5813`。
- **证据（其余读数与偏移）**：`0x1000`（`.text` vaddr 与文件偏移的差）、`0x37b940`/`0x37a940`、`0x3c3bf7`（长度字写入者，见 §30）、`0x3c2995`、`0x3ff0000000000000`（f64 `1.0`）、`0x8000000000000000`（f64 符号位掩码）；结构体偏移 `0x00` `0x08` `0x10` `0x18` `0x1c` `0x20` `0x28` `0x2d` `0x70` `0x78` `0x88` `0x8c` `0x90` `0xf0`。`Xvfb :NN -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`。
- **证据（工具/样本）**：`tools/frida_point_array.py` + `tools/frida_point_array.js`（用法见 `tools/frida_point_array.README.md`）、`tools/posy_trace.py`；样本 `fixtures/frida_triple_capture_sample.jsonl`；报文装配侧涉及 `src/graphwar_game_recorder.rs`；§37 的"1 ulp 旋钮"线索对照 `docs/44`。
- **档位**：①–⑥ 与 ⑧ **观测/逐位**；⑦ 否证 **观测**；⑨ **未知**。
- **未知（唯一的活口）**：§37 里那个"产不出来"的 `…844` 在**这 20 发里一次也没复现** —— 本节覆盖的是**人打的那一发**，语料里那 1 ulp 来自**本节没覆盖到的那一格（AI 开的那一发）**，⇒ 这一条是**推断**、缺一个真实的存在性前提；§42 去补那一格。
- **为什么这不是自证**：三条链（指针 / `sret` / 时间）独立认回同一次开火，点相等只当**判据**而不是身份依据；本构建、本机、人打的这一发上三样互相指认得干干净净，`pos` 逐位落在曲线上。本节**没有**改 `src/`。

## 41. 合并闸门的两处口径：大文件三档 + 冻结语料指纹

- **结论**：合并闸门的两处口径定死：**大文件闸三档，各自独立**（① 代码/文档 `src/ client/ docs/ tools/ tests/ examples/` + 根目录杂项上限 **100 KB**，卡死、`--allow-large` **无效**；② 文本真值表 `fixtures/` 下的 `.tsv .jsonl .md .txt .json .csv` 上限 **8 MB**，超了要 `--allow-large 'PATTERN=理由'` 且理由逐条打印；③ 二进制/压缩（`BIN_EXT` 或 git 判定的二进制）**任何大小都拦**，`--allow-large` 无效）；判档只看**路径与扩展名**（不读内容），放行语义才可预测。
- **结论（冻结语料）**：语料指纹登记在 `fixtures/guardrails.json` 的 `corpus` 字段（`count=403` 条目 / `replays=401`，逐份 sha256），把"401 → 403"那次事故制度化：`tools/bit_exact_attrib.py --check-baseline --snapshot <快照目录>` **先比语料再比数字**，多了/少了/内容变了哪个文件直接点名；换语料必须 `--update-corpus` 重登记 + 文档写明 + **三轴全部重算**。
- **证据（复跑）**：`python3 tools/merge_check.py --self-test`（造 10 个假分支只看退出码）、`python3 tools/merge_check.py --cg origin/CG …`、`python3 tools/bit_exact_attrib.py --json f.jsonl --check-baseline --axis fire …`、换语料 `python3 tools/bit_exact_attrib.py --update-corpus --snapshot <目录>`。三档的试金石：`fixtures/parse_matrix_truth.tsv`、`fixtures/callgraph_fingerprint.tsv`、`fixtures/big_truth.tsv`。
- **档位**：**观测**（工具实跑的输出与退出码）。
- **口径更正**：~~`batch_conv` 轴 = `replay_attrib --drive conv`~~ —— **不是**，`batch_conv` 轴走 `cargo run --example batch_conv --policy strict`（收敛层 `ConvPredictor::fire_batch`，见 §39/§34c）；三条轴必须**分开跑、分开报**。
- **否证**：~~`MAX_KB=100` 一刀切~~ 已作废（第十二轮被拦 52/57/61 三次）；~~"fixtures 下文本放宽到 4 MB"~~ 临时方案已作废，改成上面的三档。

## 34b. 「打不全就全部复原」**第一次拿到真机样本**：部分命中 ⇒ 回合末全部 alive:true；全清 ⇒ 不复原

- **结论**：这条规则的**档位从「推断」升到「观测」** —— 之前判据只是从指令读出（`docs/150` §4），语料里 **0 份"部分命中"的回放**（多靶子关 7 次命中全是 7/7 全清）。用户针对性打了两把，**两次都命中规则**，其中第二把**同一份文件里同时含正例与反例**：`1794176948`（一炮打掉 1 个靶子后立刻退出）⇒ 死 1 个、**回合末全部复活**；`1794177110`（先各打 1 个、第三炮一次拿下两个）⇒ 两次"死 1 个 ⇒ 全部复活"，最后一炮全清 ⇒ **不复原、直接 `EndingGame`**。
- **证据（逐 tick 原文）**：`1794176948`（士兵 231、靶子 232/233）：`tick 3716 ExecutingResults` → `tick 3889 LifeInfo 233 alive:false` → 回合末 `LifeInfo 233 alive:true`；`1794177110` 同形态出现两次，最后一次全清后进 `EndingGame` 而不复原。原文 `LifeInfo` / `GameStateInfo` 逐行读，**三条结论都不需要推理**。
- **证据（实现位置）**：判定在 `src/graphwar_target_manager.rs` 的复原函数（"**至少一个靶子活着 ⇒ 全部复原**"）；两把样本**不进冻结快照**（新样本另开目录，见 §41）。
- **档位**：**观测**（真机两把，正例 + 反例同时在同一份文件里）。
- **复跑**：`python3 - <<'PY'` 从回放 JSONL 抽 `LifeInfo`/`GameStateInfo` 的逐 tick 时间线（本节给了那三段脚本）；规则原文见 `docs/150` §4。

## 34c. 收敛层跟上 **S3**：`batch_conv` **637 → 637**（1080 批里 **2 批内部变好 / 0 批变差**），`diffconv_parity` **1290 / 1290** 仍逐位

- **结论**：S3（到达序 + 逐发挖洞）在内核落地后**收敛层跟上**：把 S3 的第二遍抽成**一个函数** `game::settle_in_order_with_holes`，内核与收敛层**都调它**；`ConvPredictor::fire_batch` 拆成"读环境变量"的薄壳 + `fire_batch_with(…, strategy)` 显式档位 ⇒ 消除了 `batch_conv` 轴与内核口径的分叉（上一节落地时登记的遗留）。
- **结论（三轴 before → after）**：`fire` **647 → 647**、`batch` **647 → 647**（这两轴的 JSONL 与改前**逐字节相同**）、`batch_conv` **637 → 637**（**2 批内部变好 / 0 批变差**）；`tests/diffconv_parity.rs` **仍成立**：固定样本 **32/32** 发逐位、全语料 **1290/1290** 发逐位（`mismatches_total = 0`），挖洞点 **349/349**。
- **结论（可做性）**：**没有做不到** —— 到达序的键是"到停点的弧长"，只需要**点列 + 该发的 `stop`**，收敛层第一遍解完就有；**不需要**速度常数 `PROJECTILE_UNITS_PER_TICK`（那是 S4 取整分桶才要的、且是**推断**值）。
- **证据（落点）**：`src/_scaffold/diffconv.rs`（`fire_batch_with` 显式档位 + `fire_batch` 薄壳；第一遍保留点列、第二遍调内核同一个函数；注释写明"并行只对士兵表成立、对掩膜不成立"）；内核侧 `src/game.rs`；回归 `tests/diffconv_parity.rs`。复跑：三轴各一条（`replay_attrib --drive fire` / `--drive batch` / `batch_conv --policy strict`），护栏 `tools/bit_exact_attrib.py` + `fixtures/guardrails.json`。
- **档位**：**观测**（源码 + 单测 + 三轴实跑）；本节**没有**新增逐位证据 —— 与真二进制对拍的仍只有上游那几条，本节证明的是"**两层口径一致**"，不是"更接近原版"。
- **副作用（负对照）**：`tests/diffconv_parity.rs` 里加了一条**会变红**的负对照（把策略改成 S1 就应红），保证这条测试不是"永绿"。
- **局限**：报文装配仍是两份；不动点迭代仍没做；headless 没跑（`client/` 是禁区）。

## 42. **LAN + AI 局造出来了**：AI 真的开了一发，三样同抓 + 直接量"喂进 `0x3c5f70` 的那个 `&Point`" —— 它**就是** `start_x`（0 ulp）；`0x3c5f70` 的调用者 = 槽 `0x9bacf0`、两个 `call`、**零个写入者**

- **结论（造局）**：`Battle(LanLobby) → Create Game → GameSetup 加 Bot(档 5) → 回合时限 5 min → Start`，房间地址 `198.18.0.1:<随机端口>`（`GameIpLabel`）；本局 3 发真的执行（`pos_read` ×3），其中**第 2 发是 AI 打的**。⚠ 回合顺序**两轮不一样**（run1 AI 先手 / run2 玩家先手）⇒ 复现剧本不能假设先后手。
- **结论（三样 + 判据）**：AI 那一发抓到 ①`0x3c2530` 的 token 列表（3 个 token = `x + 9.961`）②`0x472865` 读到的 `pts[n-1]`（`n=2871`，`pos=(-5.035913617128012, 14.996913617128012)`）③`EffectInfo` 载荷 + JSON 文本，按**指针 / `sret` / 时间**三条独立链认回来（点相等只当判据）；**把 ① 那份 token 原样喂真采样器重跑，`len` 与末点 16 字节逐位等于 ②** ⇒ "①确实是②的生产者"的硬证据。与 §40 的判据逐条比：常数 token **0 ulp 3/3**、印出来的就是 `{:.3}`(全精度 `c`) **3/3**、数组**没被改过** `diffPoints=0` **2/2**（第 1 发被障碍截断 ⇒ **照实记，不算通过也不算失败**）、`n` 没被夹小 **2/2**、载荷/JSON **逐字节相同 3/3**、`pos` **在曲线上 3/3**、`pos_x == end_x` **3/3**。
- **结论（`0x3c5f70` 的调用者）**：槽 **`0x9bacf0`**（`.got`，`.rela.dyn[22038]`，`R_X86_64_RELATIVE`，addend `0x3c5f70`）；全 `.text` 只有 **2 条** rip 引用、**都是 `call`**、**写这个槽的代码 0 条**（唯一写入者是 ld.so）。两个调用点：`0x3c5d9a`（在 `0x3c5c50` = `corrected_function` 包装内，上游唯一调用者 `0x470eb0` = **`fire_functions`**）与 `0x4f28a6`（在 `0x4f2200` = **`GraphwarFunctionInput::force_update_cb`**，输入框实时更新）。运行时 401 条 `tok_suffix` 的返回地址分布 = `{gw+4f28ac: 398, gw+3c5da0: 3}`，与静态"正好两个"**逐一对上**。
- **结论（关键否证）**：喂进 `0x3c5f70` 的 `&Point` **不是** `start_x ∓ 1 ulp` —— 三发（含 AI 那发）**逐位相同**：`pt == FunctionPoints.start_x` **3/3、0 ulp**（直接读 `rcx`，不再靠印字反推）⇒ §38 那条"差的是调用方的 `Point`"的推断**在这一发上不成立**。**1 ulp 在 AI 那一发上也没复现**（这次不是在"人打的那一侧"否掉的）。
- **结论（新观测）**：**AI 的评分路径与开火路径用的是两个不同的 `c`** —— AI 的 506 次评分里 **380 个常数是全精度**（如 `-10.438…`），只有真正开火那一发用 3 位小数。
- **证据（其余地址）**：`0x51a750`/`0x9bacb0`（`function_evolutionator` 侧槽）、`0x3c2bc0`（开火结算）、`0x9bac98`（采样器槽）、`0x4eb9d0`（求值器）、`0x4729d6`/`0x50f990`（payload 装填与 JSON 文本）、`0x3c5f68`/`0x4c8444`/`0x4712db`/`0x4723ff`/`0x4f31a0`/`0x51a9a1`/`0x502d20`/`0x471825`/`0x3c30c1`/`0x3e2d35`/`0x9bace8`；重定位条目的原文形式 `0x003c5d9a` / `0x004f28a6`、`0x5f4f50`；偏移 `0x10` `0x28` `0x29` `0x88` `0x170`；`Xvfb :NN -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`。
- **证据（工具/样本）**：`tools/gw2_step_drive.py`（造局）、`tools/lan_ai_triple.py`（三样同抓）、`tools/rela_slot.py`（重定位反查）、`tools/addr_probe.py`；样本 `fixtures/lan_ai_triple_sample.jsonl`；模块归属 `src/graphwar_game_state_manager.rs` / `src/graphwar_function_input.rs`，口径见 `docs/02-module-map.md`，AI 评分见 `docs/13-ai.md`，另有 `docs/161`。
- **档位**：①–⑦ **观测 + 逐位**（④ 含重定位条目逐位）。
- **这条否证有多强/多弱（照 AGENTS.md 写清）**：它**否掉**的是"喂进修正函数的 `Point` 差 1 ulp"这个**具体机制**（在 3 发上、0 ulp、直接读寄存器）；它**没有**否掉"语料里那 1 ulp 存在"这一事实本身 ⇒ 那 1 ulp 的**触发条件仍然未知**。本节 `src/` **一个字节没动**。

## 44. `GraphwarGameClient::process`（`0x518400`）的**节奏真值**：帧 30–67 fps 时 tick 恒 **60.00/s**；每帧 **0/1/2** 个 tick；泵**只跟着 tick 走**；引擎给的 `delta` **从不被读**

- **结论**：8 个钩子 / **5 次独立运行 5 局**、合计 **12 175 帧 / 12 856 tick**；每帧的调用者只有 **`0x515dfe`** 一个站点（4642/4642）。帧 **30.00 → 66.98 fps** 五档，tick 恒 **59.94–60.01/s**，比值 = `60 ÷ 帧率`（默认 64.90 fps ⇒ **0.924 tick/帧**；`--max-fps 30` ⇒ **1.998**）；默认参数每帧 tick 数 **0:507（11.0%）/ 1:4116 / 2:15**，另有 4 帧（4/13/37/91 tick）来自长帧与人为冻结；长帧按 `gap ÷ 16.667 ms` 成比例追赶，**追赶无上限**。
- **结论（泵与顺序）**：**泵不是每帧一次** —— `pumps` 与 `ticks` **逐帧严格相等**（五轮全部相等）⇒ **0-tick 的帧一次都没泵**，泵在 tick 那一圈里（`0x51849f`）；**tick 先、泵后**：`0x518499 call r13`（tick）→ `0x51849f call rbp`（泵），运行时 4 640/4 642 帧的顺序串是 `TPTP…`，**0 帧**是"泵在前"。
- **结论（`delta` 从不被读）**：① 指令 —— `0x518400..0x518527` 全文**没有一条 `xmm` 操作数**；② 行为 —— `--fixed-fps 10` 下引擎给的 delta **恒 100 000 µs**（n=1332，min=max），而该轮帧间隔只有 23 216 µs、tick 仍是 **60.01/s**、**1.393 tick/帧**（若按 delta 走该是 **6**）⇒ 两条独立证据。
- **证据（地址）**：`0x518400`（`process` 本体）、`0x515dfe`（唯一调用站点）、`0x518499`/`0x51849c`/`0x51849f`/`0x5184a1`（tick / 泵的调用与返回点）、`0x518489`/`0x51848e`/`0x518470`/`0x518240`（帧内分支）、`0x518527`（函数尾）、`0x515dc0`/`0x515dd1`（`[backend+0x1e0]` 的对局中门）、`0x515dd1`（门判据）、`0x3b9aca00`（1e9 ns）、`0x3a5760`/`0x3a6a54`/`0x3d3630`/`0x519450`/`0x451be5`（tick handler / 服务端泵）、`0x451ba8`/`0x4524df`/`0x42a8a0`/`0x42a8bf`/`0x42a91a`/`0x463da0`/`0x519840`（帧统计与等待）、`0x51718b`/`0x516fd0`（`wait_for_players` 忙等）、`0x1e0`（`backend` 字段偏移）、`0x100000`（Ghidra↔vaddr 换算，见 §11）。
- **证据（工具/代码）**：`tools/frida_cadence.js` + `tools/frida_cadence.py`、`tools/addr_probe.py`；被测实现 `src/graphwar_game_client.rs`、`src/_scaffold/root_wiring.rs`、`client/src/main.gd`；headless 断言 `client/tools/process_loop_check.gd` / `client/tools/assemble_check.gd` / `client/src/screens/play_screen.gd`。
- **档位**：**观测**（指令 + 运行时双证）；与 `ProcessLoop` 已对齐 5 项（每帧一次 / 先 tick 后泵 / 追赶无上限 / delta 忽略 / `probes = 帧数 + tick 数`），1 项是**我方已知差异**（`(0,0)` 也算到期，实测撞不到）。
- **未知**：① `V`（`get_fractional_tick`）的**绝对相位未知** —— 基准是 tick handler 创建时刻（`SystemTime::now()`），运行时无法复原 ⇒ **"频率"可对、"相位"不可对**（§49 的"没有真帧可对"真正指的就是这个范围）；② 真机（非 llvmpipe）帧率未知，但 tick 率与帧率**无关**已在 30/43/63/65/67 五点验过；③ `--fixed-fps` 下帧率为何从 65 掉到 43 ＝**推断**（`Graphwar.x86_64` 已 strip，没读引擎侧）；④ `wait_for_players` 忙等为什么是 1 ms / 99–127 次每秒**未知**（只观测到站点 `0x51718b` 与频率，`0x516fd0` 的函数体没逐条读）。
- **接线**：**没接** —— 方案写在当时那节（改哪 2 处、会动 5 个读数），执行决策见 §49。

## 45. **AI-vs-AI 的"收敛解"那一发抓到了（6 发，每发 6~16 个 token）**：常数 token 与真机印字 **6/6 都是 0 ulp**、喂进 `0x3c5f70` 的 `&Point` 与报文 `start_x/start_y` **6/6 逐位相同**、`pos` **6/6 在曲线上**；但每发的 `c` 离 3 位小数四舍五入边界 **1.99e-4 ~ 3.81e-4（折 1.6e11 ~ 1.8e12 ulp）** ⇒ **打印级判据结构性没有判别力**

- **结论**：3 次跑（同配方）共 **6 发**真的执行，token 数 **6 / 16 / 9 / 9 / 13 / 11**（§42 那发只有 **1** 个 token）；AI 搜索规模从"一回合 1 代"涨到"一回合 **45 ~ 109 代**"，整局采样次数 **506（§42）→ 221130（run1）**。三样判据：常数 token vs 印字 **6/6 逐位相同（0 ulp）**、印出来的就是 `{:.3}`(`c_full`) **6/6**、数组**没被改过 3/3**（`diffPoints=0`；另 3 发**被障碍截断**不可判）、`n` 没被夹小 **3/3**、`pos` **在曲线上 6/6**、`pos_x == end_x` **6/6**、`&Point` == 报文 `start_x/start_y` **6/6（0 ulp）**。
- **结论（判别力问题，本节最值钱的一条）**：这 6 发的 `c` 离四舍五入边界 **1.99e-4 / 2.34e-4 / 3.81e-4 / 2.67e-4 / 2.86e-4 / 2.91e-4**，折 ulp 是 **1.79e12 / 5.28e11 / 4.29e11 / 6.01e11 / 1.61e11 / 3.28e11**（§42 那发 1.3e-4 同量级）⇒ **1 ulp（1.1e-16 量级）要撞上边界还得再小 12 个量级**；这不是"这一发不巧"，而是**结构上不可能**靠随机收敛解撞到 ⇒ **"打印级判据"这条路结构性没有判别力**（后半句是量级**推断**）。
- **结论（1 ulp 仍未复现）**：6/6 的 `&Point`、6/6 的常数 token、3/3 的数组全是 **0 ulp**，而且三次跑都是 **AI 自己开火、AI 自己收敛**的那一发。
- **结论（附带新观测）**：同一士兵、同一 `x0` 进 `0x3c2530` 时，**开火那一次采样拿到的 `y0` 与评分那几次相差正好 1 ulp**（run1 **4/4** 发；run2/run3 的 2 发是 0 ulp ⇒ **值相关，不是恒定偏移**）；两条轨迹**只差 `pts[0].y` 这一个点**，而它正是报文里的 `start_y`。机制**未知**，但它证明这个引擎里**确实存在"同一逻辑量被算两遍、差 1 ulp"的位置**（§47 追到"抄两遍"）。
- **证据（地址）**：`0x3c5f70`（修正常数文本）/ `0x3c2530`（采样器）/ `0x4ed670`（解析器）/ `0x4eb9d0`（求值器）；`0x4724cc`（评分路径的一次采样入口）、`0x456810`（`FunctionPoints` 装配）、`0x472865`（`pos` 读取）、`0x4729d6`/`0x472e4d`/`0x50f990`（`EffectInfo` 载荷与 JSON）、`0x50eb20`（`FunctionPoints` 序列化器）。
- **证据（工具/造局）**：`tools/gw2_step_drive.py`（造 AI-vs-AI 局：Team1 一个 Bot、Team2 一个 Bot、**人类 0 人**）、`tools/lan_ai_triple.py`、`tools/lean_triple.py`、`tools/frida_lean_triple.js`（精简探针）、`tools/frida_point_array.js`；token 语义见 `docs/03-function-language.md`，AI 评分见 `docs/13-ai.md`。`Xvfb :NN -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`。
- **档位**：**观测 + 逐位**（① ② ④ ⑥）/ **观测 + 推断**（③ 的"不可能"半句）/ **观测 + 未知**（⑤ 的机制）。
- **更正**：~~"`AddBot` 弹窗第二行最右 = 难度档 5"~~ —— 同一个坐标点了 6 次后确认这条坐标描述不可靠（造局请按 `tools/gw2_step_drive.py` 的点击序）；~~"打印级判据能判 1 ulp"~~ 见上，**结构性不可能**。

## 46. **G7 结案：LocalPlayerManager 的第五道门是"向容器要 `ComputerPlayerManager` 再查它的 Bot 表"**（`0x519fb5` → `0x46c5a0`）；`Computer.state` 的 **3 → 1 → 3** 三个写入点全部抓到

- **结论**：第五道门那张表**就是 `GraphwarComputerPlayerManager` 的 Bot 表**（`HashMap<u32, BotData>`，桶 120 B）：门里那一步是"拿 `M+0x30` 那个**容器弱句柄** → `get_module_wk::<ComputerPlayerManager>`（`0x46c5a0`）→ 在 `T+0x18` 那张表里按 `player_id` 查一次"（4 条独立链都指向它）。门⑤的语义："本连接的第一个 `player_id` **已经在 Bot 表里** ⇒ 不发那 5 条身份请求"（Bot 的身份由 `add_computer_player` 自己申报：`59/50/52/54/66`）。
- **结论（写/读点）**：写 —— `add_computer_player` `0x478fc0`（`0x4790a0 call 0x440890` 插表）；删 —— `handle_entity_removed_event` `0x47a520`（key = `event+0x08`）；读 —— 本模块三个函数（`0x4785f0` / `0x479520` / `0x47a520`）**直接读 `self+0x18`**，**唯一的跨模块读点就是这道门**。**key 是 `player_id` 不是 `connection_id`**（更正：同一个 Bot 的 `player_info_event` 里 `conn` 指的是请求它的那条连接）。
- **结论（`Computer.state` 只有 3 和 1）**：`3` = 空闲/可算（建档 `0x478fe3`、`handle_tick` 收尾 `0x47864f`）；`1` = 已 `thread::spawn` 未收（`0x479dfa`）；**`0`/`2` 没有任何写入点**（有界否定 + 正对照）。
- **证据（运行时，3 局样本）**：门⑤ 求值 **3 次**（都走未命中 ⇒ 5 连发 5/5）；`get_module_wk` 返回值 **3/3 等于 CPM 盒基**；`state` 迁移 **3 次**（两个 Bot，每次 3→1→3）。
- **证据（地址）**：门链 `0x519fb5`/`0x519fb1`/`0x519f9d`/`0x519fe6`/`0x519ffd`/`0x51a009`/`0x51a00d`/`0x51a04f`/`0x51a053`/`0x51a058`/`0x51a0e0`；`get_module_wk` `0x46c5a0`/`0x46c5a9`/`0x46c5c5`/`0x46c5d3`/`0x46c600`/`0x46c730`；CPM `0x478fc0`/`0x4790a0`/`0x440890`/`0x4785f0`/`0x4786ab`/`0x4786b2`/`0x479520`/`0x479588`/`0x47958c`/`0x479570`/`0x4795d2`/`0x479610`/`0x479017`/`0x47902e`/`0x479036`/`0x47908b`/`0x4796f9`/`0x478e0e`/`0x478ef9`/`0x478ebb`/`0x478eda`/`0x478ee0`/`0x478fe3`/`0x47864f`/`0x479da4`/`0x479dfa`/`0x47a520`/`0x47a800`/`0x47e490`/`0x47dec0`/`0x438d20`/`0x3e3d7f`/`0x5ec160`/`0x51a084`/`0x51a0e0`/`0x51a5c5`/`0x519f40`/`0x2a419420`（id 常量）；字段偏移 `0x00` `0x04` `0x08` `0x0c` `0x10` `0x14` `0x18` `0x20` `0x30` `0x38` `0x48` `0x50` `0x60` `0x64` `0x68` `0x6c` `0x70` `0x78` `0x80` `0xa8` `0xe0` `0xf0` `0xFF`；`0x100000`；`Xvfb :NN -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`。
- **证据（复跑/反汇编入口）**：`../.venv/bin/python tools/addr_probe.py dis 0x519f40`（五道门 + 5 连发）/ `0x46c5a0`（`get_module_wk::<CPM>`）/ `0x478fc0`（插表 + 建档 5 条）/ `0x4785f0`（`handle_tick`：读 3 / 写 3）/ `0x479520`（`turn_info` 三道门 + spawn + 写 1）；造局 `tools/gw2_step_drive.py`、探针 `tools/frida_cpm_gates.js`；服务端 `examples/serve_match`；源码归属 `src/graphwar_computer_player_manager.rs` / `src/graphwar_local_player_manager.rs`；口径 `docs/02`、`docs/118`、`docs/161`。
- **档位**：**逐位 + 观测**（①②③）/ **观测**（④⑤）。
- **负结论（照实记）**：门⑤的**命中分支没走到**（3/3 未命中）—— 由 §48 补齐。

## 47. **`y0` 不是"算两遍"，是"从一张表里抄两遍"**：采样器在 `0x3c2bc0` 里**只有一处**调用点、`y0` 是 `[rsp+0x108]` 从 `GraphwarPlanePosManager` 表项 `+0x10` **逐字节拷贝**的；那张表**全库只有 2 个写入者**，两个都是字节拷贝

- **结论**：**"同一逻辑量算两遍"在指令级不成立** —— `0x3c2bc0`（`calculate_shot_results`）体内对采样器槽 `0x9bac98` 的引用**全函数只有 1 处**（`0x3c30c1`）；`y0` = `xmm1 ← [rsp+0x108]`，而 `[rsp+0x108]` 在采样器之前只被 `0x3c2f35` 写过一次（另一处 `0x3c414b` 是后面组装结果时复用同一栈槽）；值来自**表项 `[r8-0x10]`**（= 表项 `+0x10`），`x0` 来自同一表项 `[r8-0x18]` ⇒ **`y0` 是抄的，没有任何运算**。**也不在表的写入处**：那张表（`GraphwarPlanePosManager` 的 `HashMap<u32,(f64,f64,f64)>`）全库**只有 2 个写入者**，两个都是 `movups/movq` 逐字节拷贝 ⇒ 分叉只能在"**两条路各自拿到的是哪一张表 / 哪一刻的表**"（= 两次 `calculate_shot_results` 调用各抄一次）。
- **结论（两条 `FunctionPoints` 的生产点）**：`gw+504559` 与 `gw+3d59c4` 走**同一个序列化器 `0x50eb20`**（`{"FunctionPoints":{"owner_id":…,"start_x":…,"start_y":…,"end_x":…}}`，`start_y` = `event+0x10`，由 f64 写出器 `0x3cb760` 落笔），区别只在**谁来叫它、包成什么信封**：`gw+504559` 在 `0x504500`（一次性把一个 Event 变成字符串）里 ← 槽 `0x9bafb8` ← `0x3d89e0`（Event→JSON，6 个调用点 = `remote_event_handler` / `client_connection_handler` / `server_connection_handler` / broker）= **网络报文**；`gw+3d59c4` 在 **`0x3d5740..0x3d6076` = `graphwar_game_recorder.rs`**（`panic::Location` `150:81`）里，写的是 `{"event":<Event>,"tick":<n>}` = **回放文件记录**。**两条都没有算式** —— 都是把 `event+0x10` 那 8 字节交给同一个 f64 写出器 ⇒ **1 ulp 不在这两个点上产生，在结构体里**。
- **结论（与语料那 13 批不同源）**：§38 那 13 批是 **`x` 侧**（把 `point.x` 向零挪 1 ulp，13/13 复现回放），本节这条是 **`y` 侧**；而且那 13 批的差是 **NaN vs 数**（NaN 来自 `f(x0)` —— `sin(u)/u` 在 `u=0`，**是 `x` 的函数**，有限的 `y0` 动不了它）；量级也对不上（1 ulp 的 `y0` ≈ 1e-15，比 `c` 的 ulp 与 `{:.3}` 边界低 12 个量级）。**是否"同一类机制"仍未证**（推断：结构论证 + §38 的 13/13 复现，未做反事实）。
- **结论（有界否定，不是"没找到"）**：`0x3c2bc0` 内不可能（唯一采样点 + 纯拷贝）；表的两个写入者不可能（字节拷贝）；`calculate_shot_results` 全库**只有 2 个调用点**（开火 / AI 评分）⇒ 两条采样必然是**两次调用**。**没有**能指到分叉的指令。
- **证据（地址）**：采样器与槽 `0x9bac98`/`0x3c2530`/`0x3c30c1`；`y0` 栈槽与写入 `0x3c2f35`/`0x3c414b`/`0x3c413a`/`0x3c2f3e`/`0x3c305b`；表与写入者 `0x3c62b0`/`0x46a0d0`/`0x46ad30`/`0x46c9e0`/`0x3c64c0`/`0x3c64e8`；序列化链 `0x50eb20`/`0x50eb54`/`0x50ebb3`/`0x50ebc4`/`0x50ebd2`/`0x50ebe6`/`0x50ebf4`/`0x50ec05`/`0x50ec13`/`0x50ec27`/`0x3cb760`/`0x504500`/`0x504554`/`0x504640`/`0x5046c9`/`0x9bafb8`/`0x3d89e0`/`0x3d89f6`/`0x3d5740`/`0x3d59bf`/`0x3d59e6`/`0x3d6076`/`0x3b925c`/`0x1b925c`/`0x1bf7d2`；字段名锚 `0x1c55e9`/`0x1c506b`/`0x1c5072`/`0x1c5079`/`0x19f6c8`；`calculate_shot_results` 边界 `0x3c2bc0`/`0x3c5c4d`/`0x3c2db5`/`0x3c3bf7`；调用链 `0x470eb0`/`0x471095`/`0x47159d`/`0x4715dc`/`0x4717cd`/`0x4717d2`/`0x4717d6`/`0x47180e`/`0x471825`；AI 侧 `0x3e2830`/`0x3e331d`/`0x3e3347`/`0x9bacb0`/`0x51a750`/`0x51a994`/`0x51a9a1`；其余 `0x465a70`/`0x465f85`/`0x4758b5`/`0x3cc060`/`0x3cb910`/`0x1c48d0`/`0x3a5760`/`0x3b0830`/`0x3d4fa0`/`0x3dee00`/`0x437ce0`/`0x4592d0`/`0x459690`/`0x45a560`/`0x45aab0`/`0x47a300`/`0x486610`/`0x51a000`/`0x51d080`/`0x51b440`/`0x51f000`/`0x3c5f70`/`0x3c6b40`/`0x3c66a0`;常量 `0x8000`/`0x8000000000000025`/`0x3fe0000000000000`（0.5）/`0x3f847ae147ae147b`（0.01）/`0x7fffffffffffffff`；偏移 `0x00` `0x10` `0x18` `0x20` `0x25` `0x28` `0x30` `0x39` `0x48` `0x58` `0x70` `0x90` `0xb0` `0x108` `0x110`；`0x100000`。
- **证据（工具）**：`tools/plane_pos_chain.py`、`tools/addr_probe.py`；被测侧 `src/events.rs`、口径 `docs/02-module-map.md`。
- **档位**：**逐位**（① ② 的指令）/ **推断**（③ 的同源性）。
- **缺什么（下一轮照这 3 步能收）**：① 两条路各自读的是**哪一张表**（按容器句柄区分）；② 两次调用的**时刻差**与表内容差；③ 那张表 `+0x10` 的**上游生产者**（若它也来自 `getrandom`/熵流则归 §17 的 A 类）。本节 `src/` **一个字节没动**。

## 48. 门⑤的**命中分支打到了**（`0x51a0e0`）：自建协议服务器把"本连接的第一个 `player_info` 是 Bot"造出来

- **结论**：**补上了** §46 留下的"命中分支没走到" —— 4 局受控实验里 **2 局**打出 `gate5_found`（`0x51a0e0`）：用**自建服务器** `tools/gate5_serve.py` 按真帧格式发 `BotAdded` → 再发**第一发** `PlayerInfo`（Bot 的 `player_id`），真游戏客户端当**加入方**（LAN 列表里点 `Join`）。命中时门⑤ ⇒ `0x51a0e0` 直接收尾：`LocalPlayerManager` 那 5 条请求（`59/50/52/54/66`）**零次发出**（两条独立证据：frida `send` 钩子 **0 次** + 线上 **0 帧**）。
- **结论（为什么原版局面打不到）**：**现场复现** —— 第一发是本机玩家（229）之后，Bot 的 `player_info` 连门⑤ 都**不求值**（门④ `0x519f9d` 旧 `len != 0` 先拦）。**"连接重建"这条路成立**：第二条 `NewConnection` ⇒ 客户端**第二次** `connected_to_server_event`（`ev08` = 新 id）⇒ 门④ 的旧 len 清 0 ⇒ 下一个 `player_info` 又走门⑤，**命中**。
- **结论（边界，HARD）**：**这不能证明原版服务器会产出这种顺序** —— 顺序是自造的；命中分支的**可达性与行为**是观测，原版 LAN 局的**发生概率**仍是**未知**。
- **顺带观测**：`connected_to_server_event` 是**客户端本地**产生的 ⇒ 两条来源**不互斥**，"必须先收到线上 `ConnectedToServer`"这条推断**不成立**。
- **证据（地址）**：`0x51a0e0`（命中收尾）、`0x519f9d`（门④）、`0x519f71`（门③）、`0x519fb1`、`0x51a084`、`0x51a170`/`0x51a247`/`0x51a31e`/`0x51a3f5`/`0x51a451`（5 条身份请求的站点）、`0x478fc0`（Bot 建档）、`0x46c5a0`（`get_module_wk::<CPM>`）；线上观测到的连接 id `0x28ec1d60`/`0x26e5d0a0`/`0x1f0c9710`（样本内的连接号）；偏移 `0x00` `0x08` `0x60` `0x64` `0x68` `0x6c`。
- **证据（工具）**：`tools/gate5_serve.py`（自建协议服务器）、`tools/frida_cpm_gates.js`（门读数）、`tools/capture_net_raw.js`（线上帧）、`tools/gw2_step_drive.py`（点 UI）；协议口径 `docs/09`、旧记录 `docs/archive/33`、事件分类 `docs/07`。
- **档位**：**观测**（真游戏 + 真帧格式 + frida 逐条读数）。
- **未跑 / 推断**：两台真客户端互连（A 建房加 Bot、B 加入）—— **推断结构上打不到**（门③ 要求 `player_info.connection_id == 本连接 id`，而 Bot 的 `player_info` 是房主连接），**没跑这一局**，缺的样本是"第二台真客户端加入 + 抓 B 收到的 `player_info` 序列"；纯 Bot 客户端入口不存在。

## 49. `drive_frame` 接不接：**不接**（决策，不是评估）—— 判据是"读数会变、画面一位不变"，而**可见时序的缺口在消费者不在驱动**

- **结论（决策）**：**不接** —— `src/_scaffold/graphwar_root_node_class.rs` 与 `client/src/screens/play_screen.gd` 零改动。原版节奏真值见 §44（每引擎帧**一次** `GameClient::process`，`0x515dfe` 唯一站点、64/64/64 逐秒等于引擎帧；内部按墙钟 60 tick/s 追赶、泵只跟 tick 走、tick 先泵后、`delta` 从不被读、长帧无上限追赶、只在**对局中**跑（菜单 28 窗口 0/s））。
- **结论（唯一的新测量：`V` 的消费者是谁）**：**读数会变、画面不变** —— 生产路径里 `EntityDrawer` 的 `V` 来自 `set_ring(..., _curve_tick)` 的**代偿支**；内核钟（`fractional_tick`）那条支要求"位置表非空 **且** 门 attach"，生产里两者都没有 ⇒ **`kernel_clock()` 一次都不被调**。实测把内核钟从 0.49 推到 60，画出来的弧**逐位没变**（张开 `1.047197580` rad）。
- **结论（只接 `V` 会立刻出事）**：**准备圈立刻饱和** —— `H = min(π/6 + (V − base)/60, 1.0733775)`，而 `base` 来自 `_curve_tick`（≈1.0）⇒ `V=60` 时 `H` 撞上限；实测张开 **`2.146754980` rad**（= 2 × 1.0733775）⇒ **`V` 与 `base` 必须同一支钟、同一改动里换**。
- **结论（触发条件，T1/T2/T3 一起满足才接）**：**T1** = `V` **与 `base` 同时**改由内核钟供给（= `set_fractional_tick` / `set_ring` 的实参不再是 `_curve_tick`）或位置表出现生产写入者；**T2** = "对局中"门在**联机 / 回放**两态各有一次 `GameClient::process` 的每秒次数观测（原版门 `0x515dd1` 判 `[backend+0x1e0]`，我方只有 `_running` 这个近似）；**T3** = 生产路径出现 `tick_event` 的订阅者。
- **证据（地址）**：`0x515dfe`（`process` 唯一站点）、`0x515dd1` + `0x1e0`（对局中门）、`0x518400`（`process`）、`0x5184a1`（返回点）、`0x519530`（tick 事件）、`0x3e3347`（`set_ring` 的代偿支）、`0x451be5`（服务端线程的另一个 60/s 泵）。
- **证据（决策怎么钉住）**：两条 headless 断言组 —— `client/tools/process_loop_check.gd` 第 9 组（生产源码无驱动符号、无收件人时泵只抽干队列、接上后读数变成什么）+ `client/tools/play_flow_check.gd` 5.1/5.2 组（`V` 的来源 + 画面不变 + 饱和 + T1 tripwire）；**变异测试**证明它们会红。复跑：`cargo test --offline` / `cargo test --offline --features gdext-bindings`（**最后**跑，否则 `.so` 没 gdext）/ `cargo build --offline --features gdext-bindings && cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so` / headless 自检见 `client/run.sh selftest`。
- **档位**：**观测**（③④ 运行时 + 文件文本）/ 决策（②⑥⑦）。
- **未知 / 诚实清单**：① 原版**回放 / 联机**里 `GameClient::process` 跑不跑 = **未知**（需 T2）；② 原版 `base`（`map[i]`）的**写入者未知**，换 V/base 到同一支钟之前必须先解这条，否则准备圈的起始量仍是猜的；③ `V` 的**绝对相位未知**（§44）；④ 回放里若接上会不会与服务端的第二个 tick 源打架 = **推断**（`GwReplayDriver` 自己按 tick 推），需要跨线程观测（跨线程未测）。
- **被部分证伪的旧理由**：~~"接驱动会静默改 `EntityDrawer` 的 `V`"~~ —— 接线改的是**读数**、画面不变（实测）；真正的风险是 `base` 的写入者未解 ⇒ 现在接只会把两个未解项焊在一起。

## 50. **`FunctionPoints`（tag 37）没有构造点** —— 四形态复扫 + 五种扩展形态 + store 判据 + 反向取证**全部为 0**；那条负结论从"有界否定"升级为**硬结论**

- **结论**：**这个二进制里，tag 37 的 word 只被"读"，从来没有被"写"** —— 四形态扫描命中 **1 处**（`0x4758b5`，形态③直写），而它是 `cmp` 的**比较操作数**（下一条 `0x4758bf cmp [rsi],%rax`）；**store 判据 0 处**；值追踪 + store + escapes + 反向取证**四种玩法全为 0**。⇒ ~~"或者用了本文没扫到的形态"~~ 改口：不是没扫到，是**算术上构造不出来**（`imm64` 全库唯一 + 封闭枚举）；而"**被搬来搬去**"那半句**被支持**（只有比较，没有写入）。
- **证据（正对照 6 条全绿，负结论的必要条件）**：**A1 变异**（拿 tag 15 的真字节把 `add %rax,0xf` 的立即数改成 `0x25` ⇒ 同一条判据必须报 **tag 37**）、**B0** 形态③、**C0** `0x4758b5` 之后是 `cmp`、**D0** 值追踪认 tag 15、**E0** 两步累加 `2^63+0x20+5` ⇒ tag 37、**S1/S2** store 判据在 tag 44 上给出 `0x4729cc`/`0x472e43`（**与 §37 ① 的两个生产者逐址相同**）。
- **证据（唯一 materialize 点）**：`0x4758b5` 紧接着 `0x4758bf cmp [rsi],%rax`（= `match event { FunctionPoints(..) => … }`）；全库**没有任何一条** `add/or/lea` 能把 `2^63` 补成 `2^63|0x25`，也没有任何一条 store 写下过这个值。
- **结论（覆盖面，照实写）**：本机**只有 2 份** `.so`（`2026-08-28` x86-64 + `android-2.0.60` arm64）；任务书列的 `windows-2.0.60` / `windows-early2026` **不存在**（与 `docs/07` §7.1.1 同一条）⇒ 全量复扫**只覆盖 x86-64**，arm64 只做定点抽查（tag 37 **未查**，标**未知**）。
- **结论（方法上的重要一条）**：**全库有 12 个 tag 也没有 store 站点**（`25/32/36/37/38/39/47/62/63/65/72/73`）⇒ "没有 store"**单独不足以**证明"没有构造"，真正的证据是 **imm64 的算术封闭**（本节的反向取证）。
- **证据（地址）**：`0x4758b5`/`0x4758bf`/`0x4758b0`/`0x4758c2`/`0x4758c8`/`0x4759ba`；tag44 的生产者与函数边界 `0x4729cc`/`0x472e43`/`0x472470`/`0x4bf09b`/`0x4e2dd4`；同函数内其它 tag `0x474b8d`/`0x474b97`/`0x474b9b`/`0x4748b7`/`0x4a0929`；`getrandom`/hash 相关 `0x47dec0`（§17）；扩展形态抽查点 `0x3f20f0`/`0x3f1b30`/`0x3b0cd3`/`0x3b0d06`/`0x3bb690`/`0x3e8cc3`/`0x4569d3`/`0x456cd3`/`0x5e4b50`/`0x5e4c99`/`0x5e4db7`/`0x606dc7`/`0x4aaaa9`/`0x4b0c10`/`0x6a58ed`/`0x6a5ccf`/`0x8806f0`/`0x6ba813`/`0x6ba846`/`0x82211f`/`0x8259d2`/`0x6b02d0`/`0x6b077f`/`0x919ece`/`0x920507`/`0x91aa9f`/`0x54f08c`/`0x6823ac`/`0x7e90e1`/`0x4759ba`/`0x5f94c5`；tick/事件边界的邻近站点 `0x3d3630`/`0x3e2830`/`0x3e3347`/`0x45aab0`/`0x45560a`；`movabs` 立即数家族 `0x8000000000000025`/`0x7fffffffffffffff`/`0x8000000000000000`；常量 `0x25`/`0x20`/`0x50`/`0x120`/`0x3f`/`0x19`/`0x26`/`0x15`/`0x24`/`0x16`/`0x3e`/`0x45`/`0x0f`/`0x10`；`0x1000`（`.text` vaddr 偏移差）、`0x8000`。
- **证据（工具/样本）**：`tools/addr_probe.py`（四形态）、`tools/tag_ctor_gaps.py`（store/反向取证复扫）、`fixtures/tag37_rescan88.tsv`；被测归属 `src/graphwar_game_state_manager.rs`。
- **档位**：**逐位**（指令 + `imm64` 全库唯一 + 封闭枚举）/ **观测**（扫描读数）。
- **未知**：① **arm64** 上 tag 37 有没有构造点（工具都是 x86-only，capstone x86 解码；arm64 要另写 `movz/movk` 版本）；② 值追踪不跟 XMM / 不跟跨函数 / 不跟 `memcpy`（各自兜底见原表）；③ 其余 11 个"无 store"的 tag 为什么也这样（可能是"由变量拼 tag"的通用写法，或 `Event` 之外的载体）；④ **"被搬来搬去"具体是哪条 `memcpy`** —— 本节只证"没有写出"，没证"怎么进来的"。
- **一条推断（标档位）**：tag word 在本进程内**从不被写出** ⇒ `FunctionPoints` 事件在本进程里**只可能由外部注入/拷贝进来**（推断）。

## 51. 门⑤ 的**真房源顺序**抓到了：真服务器**先**发 `PlayerInfo`（带**房主**的连接号）、**后**发 `BotAdded`；真客户端只在自己那条连接上走到门⑤ ⇒ **7 次求值 0 命中**

- **结论**：真房源加 Bot 时 **`PlayerInfo` 先、`BotAdded` 后，3/3 次**（相隔 **+1 ms / +55 ms / +50 ms**），中间夹 8 条实体帧（`TeamInfo`/`ColorInfo`/`SoldierInfo`/`EntityEffectInfo`）；**两条帧同属房主那条连接**（`conn=228`）。那个 `PlayerInfo` 的 `connection_id` **= 发 `NewBotRequest` 的那条连接**（3/3 都是 228）⇒ **Bot 挂在"请求它的那条连接"上，不跟新连接走**。
- **结论（门⑤ 在真房源下不会命中）**：加入方（`conn=235`）收到的**第一发** `player_info` 有 **2/3 是 Bot 的**，但 `conn` 仍是 **228** ⇒ 被门③（`0x519f71`）**直接拦掉**；它能走到门⑤ 的那一发是**它自己**（`pid=236`），此时 Bot 表**是空的**。5 局 7 个客户端进程共 **7 次 `gate5_enter`、7 次 `gate5_miss`、0 次 `gate5_found`**；真房源里唯一"表里已有该 Bot 且 `conn` 匹配"的局面出现在**别人加入触发的重播**上，被**门④** 拦（`vec_len=2`）。
- **结论（与 §48 四局面的对照）**：`selffirst`（自己先、Bot 晚到）与**真房主逐帧一致**（真房源更极端：重播那次表里已有仍是门④ 拦）；`nobot` 与**真加入方**一致；**`hit` 与 `rebuild` 在真房源里没有对应物** —— 服务器从不让 Bot 挂到别人的新连接上。
- **证据（地址）**：`0x519f71`（门③）、`0x46c5a0`（`get_module_wk`）、`0x1160`（`Xvfb :NN -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`）。
- **证据（工具/造局）**：房主/加入方两条真实例 + `tools/frida_gate5_wire.js`（门读数 + 线上帧对齐）、`tools/gate5_real_join.py`（`Join IP` 入口）、`tools/gw2_lan_capture.py`（抓帧）、`tools/gw2_step_drive.py`；协议口径 `docs/09`。
- **档位**：**观测**（真服务器 + 线上原文 + frida 逐条读数）。
- **卡点 / 缺什么（照实记）**：① LAN 列表在**两个真实例之间不通**（房主广播 169 次、加入方**收到 0 次**）⇒ 改用 UI 的 `Join IP`；② 加入方**自己**点 AddBot 那一局**没跑成**（有人加入后 GameSetup 整屏上移 ≈**255 px**，旧坐标点空）⇒ "请求方视角"只用房主证明；③ `BotAdded` 是否也发给非请求方只有 **1 个负样本**。

## 52. `addr_probe.py tags` 认**第五种形态**（③ 之后再修饰）：`0x469035 + or rdx,4` 现在算成 **55**；总数仍 **3379**、换桶只 **3** 处、**tag 37 没有新增构造点**；顺带裁决 `LocalPlayer` 那组"文档与指令差 1"

- **结论**：形态 **③′**（③ 之后再修饰）被认进来：`0x469035` + `or %rdx,4` ⇒ 现在算成 tag **55**（`kind = FORM3+or`、`tag_site = 0x46903f`；tag 55 由 1 处变 2 处）。**总数 3379 → 3379**（站点地址集合**逐个不变**，只有桶变了），tag 桶 **67 → 66**；**换桶只 3 处**：`0x469035` 51→**55**、`0x468ef8` 51→**53**、`0x473d04` 62→**71** ⇒ tag 51 4→2 / 53 1→2 / 55 1→2 / 62 1→**0** / 71 1→2。**tag 37 仍只有 `0x4758b5` 一处、`kind` 仍 `movabs`** ⇒ §50 的硬结论逐址不变。
- **结论（③′ 判据）**：算术部分与形态④**同一套**（`_mod_after()`）—— 只认 movabs 之后第一个写同一寄存器的 `add/or/inc/lea` 正立即数（`or` 用按位或、结果 `≤ 0x7f`、值没变不算）；`add reg,-k`（全库 **76** 处）、`sub/dec/xor/mov/cmp/call` 一律**不折**；**外加一条正面证据**（`_game_side()`：该点所在函数的 `panic::Location` 投票必须指向 `src/*.rs`）。
- **结论（为什么不误伤 std）**：两层 —— **(a) 符号**层：std 的主模式是 `add reg,-k`（76 处）与 `mov/movabs/call/pop/push/dec`，判据一律判死；**(b) 证据**层：35 处 positive 候选里 **32 处**所在函数**没有任何** `src/*.rs` 投票（`0x52c296`…`0x81e7fd`，全部落在被投票函数地址覆盖 `[0x3a2e10, 0x523c18]` **之外**）⇒ 折它们等于凭空造 tag 2..16 的构造点 ⇒ **不折**。
- **结论（裁决"文档与指令差 1"）**：**文档没错，是复算用了错的基址** —— `0x519f4e` 给的是 `isize::MAX`（`0x7fff_ffff_ffff_ffff`），**不是** `2^63` ⇒ `0x7fff…+0x43 = 0x8000…042 = 66`、`+0x37 = 0x8000…036 = 54`，**5 处全对、一个数没改**。
- **证据（地址）**：形态点 `0x469035`/`0x46903f`/`0x468ef8`/`0x468f02`/`0x473d04`/`0x473d0e`/`0x473d00`/`0x473d12`/`0x7840b9`/`0x468d80`；候选与投票覆盖 `0x52c296`…`0x81e7fd`（32 处）＋ `0x541e81`/`0x58e108`/`0x5b7bec`/`0x5b7c32`/`0x5eec9e`/`0x5ef274`/`0x5ef32d`/`0x5f631e`/`0x61fa32`/`0x6d9099`/`0x75ec1c`/`0x75ef87`/`0x75f724`/`0x769a60`/`0x76afd1`/`0x770dfc`/`0x7712d0`/`0x77320f`/`0x7790bc`/`0x780c81`/`0x784211`/`0x7848ea`/`0x7848f9`/`0x784a81`/`0x78f829`/`0x78fded`/`0x81c1a9`/`0x81d2c5`/`0x81d689`/`0x81c1a0`；tag44 的两个生产者 `0x4729cc`/`0x472e43`（§37）及其函数边界 `0x472470`；同函数的形态候选 `0x3f20f0`/`0x3f1b30`/`0x474b8d`；tag37 `0x4758b5`/`0x4758b0`；LocalPlayer 那 5 处 `0x519f4e`/`0x519f58`/`0x519fcf`/`0x519faf`/`0x51a162`/`0x51a443`/`0x51a239`/`0x51a310`/`0x51a3e7`；`2^63` 家族 `0x8000000000000042`/`0x8000000000000043`/`0x7fffffffffffffff`；常量 `0x8000`/`0x7f`/`0x43`/`0x37`/`0x33`/`0x3c`/`0x35`/`0x25`/`0x26`/`0x10`；`0x9bac80`；PE/其它构建抽样 `0x102d1a`/`0x102e4e`/`0x590c7`/`0xe8acd`。
- **证据（工具/样本）**：`tools/addr_probe.py tags`（本节改了它）、`tools/tag_ctor_gaps.py`、`tools/pe_dis.py`（PE 抽检）；表 `fixtures/tag_counts91.tsv`、`fixtures/tag_sites91.tsv`；被测归属 `src/graphwar_local_player_manager.rs`；tag 体系口径 `docs/07`、`docs/161`。
- **档位**：**逐位**（指令）/ **观测**（扫描读数）。
- **改动的风险点（照实记）**：③′ 放宽了"正立即数"的接受范围，靠 `_game_side()` 的 Location 投票挡误判；若将来发现某原版函数没有 `panic::Location`（如纯汇编/被内联），这条判据会把真构造点误杀 —— 这是本节的**已知弱点**。

## 53. 视觉帧对拍：**原版真机 vs 我方客户端**，同一屏同一串点击下的三层判据（客户端第一次有"视觉真值"）

- **结论**：`S1 menu` 主菜单 **过**（跨侧 **0 / 2 227 200** px，两帧**逐字节相同**，sha256 `32fb5095…`，两侧连跑 3 帧都是它）；`S2 replay_lobby` **不过（L1）** —— 91 625 px（4.114 %），只差**列表行**（`y ≤ 237`）：多出"文件名 + 大小×2"两列、日期**没有秒**、**没有关卡名**、4 个图标按钮变成**空框**、▶ 变小；`S3 replay_play` **不过（L1）** 920 469 px（41.328 %）—— **我方没有士兵精灵（只有准备圈 3 个红箭头）、没有靶子、没有名字标签**，整屏版式不同（我方保留表达式键盘 + Fire + 底部状态栏；原版是 ⏮▶⏭ 三键 + `f(x)=` 行），棋盘几何也不一样；`S4 replay_end`（等 45 s）**不过（L1）** 1 168 387 px（52.460 %）—— **行为差**：原版这 45 s **根本没走**（全屏只有 270 px 变 = 输入框光标闪），我方播到 `tick 2276/2276`（35.33 % 像素变）。
- **证据（判据口径）**：三层判据 L1（均值/主色）/ L2（24 块超限）/ L3（差异像素）写在**采集前冻结**的判据文件 `fixtures/frame_diff_thresholds.txt`（+ `_amend1`）里，**跑之前提交**；数字入库 `fixtures/frame_diff_results.tsv` + `fixtures/frame_diff_blocks.tsv`。**L3 只在 L1/L2 都过时才算数**，所以 ②③④ 的 L3 只是参考量。
- **证据（复跑）**：
  ```bash
  python3 tools/frame_capture.py --side original --flow replay --seed-replays --out $W/cap_orig --display-num 81
  python3 tools/frame_capture.py --side ours     --flow replay --seed-replays --out $W/cap_mine --display-num 82
  python3 tools/frame_diff.py --orig $W/cap_orig --mine $W/cap_mine --screens menu,replay_lobby,replay_play,replay_end
  python3 -c "import hashlib;print(hashlib.sha256(open('fixtures/frame_diff_thresholds.txt','rb').read()).hexdigest())"   # 门槛没被改
  ```
  ⚠ **`--flow replay` 必须带 `--seed-replays`**：不播种时两侧都停在**空回放列表/黑画面**，`frame_diff` 会给出**漂亮的假 0 px**（`tools/frame_capture.py` 已加硬闸，缺了直接报错退出）。部署前置：`cargo build --offline --features gdext-bindings && cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/`；headless 侧另有 `client/tools/entity_drawer_check.gd`（`Xvfb :NN -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`）。
- **档位**：**观测**（真机真帧，逐屏逐块）。
- **不能支撑的结论**：我方回放屏"缺元素"是**渲染层**问题还是**喂数据**问题 = **未知** —— 只拍到画面，没有 dump 我方 `EntityDrawer` 的输入表；`client/tools/entity_drawer_check.gd` 能查，但**它的断言是自洽的、不能代替真机帧**。三屏"不过"里**不能**归因于"差一点"：②③④ 每一屏都指到了具体缺的元素/行为。

## 54. 引擎版本混淆项**消除**：让原版那份 **Godot 4.7.0** 跑我方工程 —— 三屏差异**既不是**引擎版本、**也不是**部署形态造成的

- **结论**：原版那份 **4.7.0** 引擎**能**跑我方工程，但只有一条路：导出 **pck + 同名二进制**（它是 *release export template*，`--path` / `--main-pack` / 位置参数全被编掉）。两条单变量对照：② 同一份 pck 只换引擎（4.7.0 vs 4.7.2）⇒ `menu` / `replay_lobby` **PNG 逐字节相同**；`replay_play` 差 1 062 px（0.0477 %，bbox `x 680–718, y 1094–1141` = **只有底部状态行里那个 `tick` 数字**）、`replay_end` 差 348 373 px（15.6417 %，**播放相位** `tick 1553/2276` vs `1208/2276`，版式/键盘/状态行/棋盘逐像素相同）；③ 同一个引擎只换跑法（`--path client` vs 导出 pck）⇒ `menu` / `replay_lobby` 也 **0 像素**。⇒ **"三屏不过"是我方 UI 本身**（缺元素 + 版式），换引擎前后跨侧数**几乎逐位相同**（`replay_lobby` 上 A-vs-B ≡ A-vs-C，连超限块编号都一样），换引擎既不掩盖也不放大它。
- **证据（四路采集 + 五份 TSV）**：A = 原版真机；B = 我方 4.7.2 `--path`；C = 我方 4.7.0 + 导出 pck；D = 我方 4.7.2 + 导出 pck；`fixtures/frame_diff_AvsB_ours472path.tsv`、`frame_diff_AvsC_ours470pck.tsv`、`frame_diff_CvsD_engine_only.tsv`、`frame_diff_BvsD_form_only.tsv` + 对应 blocks 表。`python3 tools/extract_assets.py --pck $WS/Graphwar.pck` **首次必做**（资产从自己的 pck 解）；`tools/Godot_v4.7.2-stable_linux.x86_64` 与导出模板都在 `.reference/`。
- **档位**：**观测**（单变量对照，逐字节相同是硬判据）。
- **顺带量到的一条**：`S3`/`S4` 的"播到第几 tick"**本身不可复现**（同一构建两次采集的 tick 数不同）⇒ 静态屏可以用来判版式，**播放态屏的像素差不能单独当回归判据**（对 §53 的"播完屏判据"是加强说明）。
- **与 §53 记录不符的两处（如实登记，不偷偷改）**：`menu` / `replay_lobby` 在 §53 里是"0 像素"但**不是"逐字节相同"**的表述，本节把它升到逐字节；`replay_end` 在 §53 的 0.0121 % 与本节"0 px"的差别来自**播放相位不可复现**，不是判据变了。
- **诚实清单**：① B-vs-D（同引擎、只换跑法）在静态屏上**就该**有差，实测 0 像素 + PNG 逐字节相同 ⇒ 说明静态屏对**换引擎/换跑法**这组单变量**不敏感**；② 我方回放屏"缺元素"是渲染层还是喂数据层 = **未知**（同 §53）；③ 只做了一次采集，**没有**做多次重复的噪声地板测量（§55 补上了）。
- **复跑**：四条 `frame_capture.py`（`--side original|ours`，`--display-num` 81–84）+ 四条 `frame_diff.py` 两两组合，见上五份 TSV；门槛 sha256 自检同 §53。

## 55. 回放播放屏（S3/S4）第一次**载入即暂停**并与原版帧逐元素对齐：跨侧差异 41.33 % → **8.07 %**，L1 **过**、L2 超限块 **19 → 2**；棋盘几何四个数落到 1–2 px

- **结论**：① **载入即暂停做成了** —— 改前 3 帧 sha256 各不同（噪声地板 0.130 %），改后 `replay_play` / `replay_end` 各 3 帧 sha256 **全同**（`42c7eb581b56c4af…`，噪声地板 0.000 %）、45 s 前后帧差 **0 px**（原版同一次采集也是 0 px）；缺的是**时钟起点**、不只是 `play()`。② **版式逐项对上**：左 `⏮▶⏭` 96×96 @(0/100/200, 582)、右 3 键 338×96 @(1582, 432/532/632)、**无键盘、无 Fire、无状态行**（原改前是键盘 36 键 + Fire + `00:00` + 自造状态行）；逐元素 bbox 误差 ≤1 px。③ **棋盘几何**：错的是**右列宽度**、不是比例 —— 白底 + 轴线交点从 1336×800 @(303,131)、交点 (970,530) 改成 **1272×761 @(303,200)、交点 (938,579)**（四个数 Δ≤2 px）。④ **实体**：**数据层成了、渲染层没成** —— `actors()` = 2、位置与原版帧差 1–2 px、红箭头**消失**，但 **sprite 仍画不出**（根因是 §58 的 `scale.x` 漏 `k`）。
- **证据（`frame_diff` 数字）**：`replay_play` L1 **19.382 → 0.229（过）**、超限块 **19 → 2**、最差块 (0,4) 60.454 → (2,2) **3.381**；主色占比差 4.839 pp → **0.156 pp**（门槛 2.0）；差异像素 920 469 → **179 629**（41.33 % → 8.07 %）。`replay_end` 同样 **0.229 / 2 块 / 3.381**（与 `replay_play` **逐位相同**，因为两边都静止了）。
- **证据（工具/复跑）**：`tools/frame_capture.py` + `tools/frame_diff.py`（同一把尺子）、`client/tools/replay_entity_dump.gd` + `tools/replay_entity_dump.gd`（**先 dump 输入表再判渲染**）；目标坐标冻结在 `fixtures/replay_screen_targets.txt`；被测实现 `client/src/screens/play_screen.gd`、`recovered-src/play_screen.tscn`、`src/entity_drawer.rs`（`update_sprite` 在 `0x4b9530`）；断言 `tests/entity_drawer.rs`、`client/tools/entity_drawer_check.gd`。
- **档位**：①②③⑤ **观测**（真机真帧）；④ 数据层 **观测**、渲染层 **未做成**（当时）。
- **未知 / 推断**：**载入 tick 是推断出来的**，三条真帧证据把它夹在区间里；缺 frida 冻 tick 的直接证据。`ShowExtraButtons` 与"回放模式下只有这两颗 disabled"的**语义解释是推断**。另一条坑：**`set_targets()` 这条怀疑不成立** —— 回放分支里靶子早就有路。
- **被更正的一条**：`update_sprite` 的公式在写作时**漏了 x 分量的 `k`**（当时按"恒 2.13 px"当根因），已按指令更正 —— 见 §58。

## 56. 回放列表行（S2）：把"只差一行"做成**整屏 0 像素差** —— 列集合、关卡名来源、模式图标全是回放内容

- **结论**：`S2 replay_lobby` 从"整行都不对"变成**一个像素都不差**：L1 `l1_dmean_max` **2.204 → 0.0**（过）、L2 超限块 **5 → 0**、L3 差异像素 **91 625 px / 4.1139 % → 0 px / 0.0000 %**、`max|Δch|` **255 → 0**；改前差异 bbox 是 `(0,0)–(1916,237)`（**只在行带上**），`y > 237` 的 18 块**始终 0 像素差**（回归护栏）；冻结的**7 项列 bbox 全部 0 px 误差**（`fixtures/replay_lobby_targets.txt`，容差 ≤8 px）。
- **结论（列集合与内容来源）**：原版一行的列 = 文件名 / 大小 / 日期（**到秒**）/ 关卡名 / 模式图标 / ▶，**全是回放内容**：关卡名从回放文件的 gzip JSONL 里读（**只解压到需要的那段**），模式图标按 `mode` 四元组选（`GraphwarButton` 的最小尺寸规则是**推断**：四个模式按钮与 ▶ 的真帧尺寸对不上整数网格）。
- **证据（既有缺陷就地在本题修掉）**：**返回键圆角处 152 个像素** —— 原版圆角外侧 8 个角是**页面底色**、我方是面板色；本屏就地修（每个含返回键的屏少 152 px，这也解释了 §57 的"每屏 152 px"）。
- **证据（复跑）**：`python3 tools/frame_capture.py --side original --flow replay --seed-replays --out $W/cap_orig --display-num 83` / `--side ours … --display-num 84` + `tools/frame_diff.py`；顺带把 `tools/frame_capture.py` 里我方 ▶ 的点击点从 `(1619,124)` 移到 `(1813,133)`（**只动这一行**）；单测 `cargo test --offline --lib replay_meta -- --nocapture`（`src/_scaffold/replay_meta.rs`，新增 7 条）。
- **档位**：**观测**（真帧 + 恢复出的 `recovered-src/replay_entry.tscn`）。
- **未知**：① 原版**是否整份解压** gzip 读元数据 —— **未知**（这条读取路径在 `libgraphwarrust.so` 里**没有定位**）；顺带**证伪**一条旧注释："400 份 ≈ 64 MB、整份解压太贵" —— 实测 403 份 gzip 合计 **1.09 MB**；② 回放文件损坏时原版显示什么 —— **未知**（冻结语料里没有这种样本）。

## 57. 视觉真值扩到**静态两屏**：战役选择屏 + 关卡弹窗都做到 **0 像素**

- **结论**：静态两屏能拿真值 —— `--flow static` 两侧各跑一次（各约 15 s）、`manifest.ok=true`、每屏 3 帧。改前 `campaign` 跨侧 **3979 px（0.1787 %，max|Δ| = 32）**、`level_popup` **2396 px（0.1076 %，max|Δ| = 22）**，两屏都是 L1/L2 过、**L3 不过**；改后**两屏都 0 像素、`max|Δ| = 0`、24 块全 0** ⇒ L1/L2/L3 **全过**（与主菜单同级）。
- **结论（差在哪，两处都不是"版式差一点"）**：① **21 个关卡数字的字色**（原版三态 223/242/255，我方一律 255）；② **返回键圆角外侧 8 个角**（原版 = 页面底色，我方 = 面板色），**每屏 152 px**（与 §56 就地修掉的是同一个缺陷）。
- **证据（回归验证）**：既有回放流**没被改坏** —— 四屏数字与 §53 夹具**逐项相同**，唯一变化是"每屏少 152 px"（正是 ② 那 8 个角被修掉）。数字入库 `fixtures/frame_diff_results_static.tsv` + `fixtures/frame_diff_blocks_static.tsv`；目标坐标 `fixtures/static_screens_targets.txt`；门槛 `fixtures/frame_diff_thresholds.txt` / `_amend1`。
- **证据（复跑）**：`tools/frame_capture.py --flow static`（两侧，`--display-num` 区分，屏幕 `Xvfb :NN -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`）+ `python3 tools/frame_diff.py --orig … --mine … --screens campaign,level_popup`；部署前置同 §53（`libgw2_rebuild.so` 覆盖、`client/project.godot`）。
- **档位**：**观测**（真机真帧，逐块逐像素）；字色机理 = **推断**。
- **为什么字色是三态**：原版按"已通关/可玩/未解锁"给不同灰度（推断），我方一律画最亮 ⇒ 只改配色不改逻辑即可逐像素。

## 58. `update_sprite`（`0x4b9530`）的**复原错误**：`scale.x` 漏了 `k` —— 客户端像素对拍抓到的第一个源码级 bug

- **结论**：精灵恒 2.13 px 宽**不是"没画"，是公式错** —— `scale.x` 漏了一个 `k`（`k = size.x/50`）⇒ 宽度与高度差 **25 倍**，肉眼就是一条线。**正确公式** `scale = ( (s·k/60)·(128/tex_w) , (k/−60)·(128/tex_w) )`（x86 全部指令 + arm64 结构一致）。
- **结论（修完画出来了）**：士兵彩色像素 **6 → 521**、靶子 **0 → 408**（靶子 bbox 与真帧差 ≤2 px）；`replay_play` 8.062 % → **8.059 %**、L2 超限块 **2 → 1**。
- **结论（剩下的 8 % 是什么）**：**76 % 落在棋盘区**（我方 `1272×761` vs 原版 `1273×762`、轴交点差 1 px ⇒ 每条网格线整体错 1 px）；其余 = 底部行（`f(x)` 文本 / 修正常数 Δ10）+ 士兵的 hat/body 两个部件 + 名字标签。
- **证据（地址与常量）**：`0x4b9530`（`update_sprite`）；常量 `0x42480000`（50.0f）、`0x42700000`（60.0f）、`0xC2700000`（−60.0f）、`0x55`（128 的 u8 形式）；`0x1b9fc8` / `0x19e880` / `0x19c630` / `0x19d1b0` / `0x1baacc`（公式用到的 `.rodata` 常量槽）、`0x4bf418`（相邻的绘制入口）、`0x60`/`0x20`（结构体偏移）。
- **证据（回归锁）**：`tests/entity_drawer.rs` + `src/entity_drawer.rs`；headless 侧 `client/tools/entity_drawer_check.gd` + `tools/entity_drawer_check.gd`；像素侧 `tools/frame_capture.py` + `tools/frame_diff.py`。
- **档位**：①② **逐位**（指令 + 常量）；③④⑤ **观测**（真帧）。
- **为什么这条值钱**：**客户端像素对拍抓到的第一个源码级 bug** —— 而 `cargo test` 与 headless 自检在修之前**都是绿的**（自写断言只能证明自洽，抓不到"公式漏乘一个因子"这类与真机不一致）。

## 59. 回放播放屏 S3/S4：三件按贡献排序（棋盘 1 px 取整 / 底部行 / 士兵三件套 + 名字标签）—— 跨侧 8.062 % → **0.217 %**，L1 **过**、L2 **24 块全过**、L3 仍不过

- **结论**：按贡献排序修三件：**棋盘 1 px**（网格线整体错 1 px，根因是取整与 `1273×762` 的右/下边界处理）、**底部行**（`f(x)` 文本与修正常数标签）、**士兵三件套 + 名字标签**（hat/body/face 三个部件与名字的栅格化）。结果：跨侧差异 **8.062 % → 0.217 %**、L1 **过**、L2 **24 块全过**、L3 仍不过（L3 只在 L1/L2 都过时才算数，见 §53 口径）。
- **证据（地址）**：`0x4bb6b0`（棋盘/网格相关的绘制入口）、`0x4b2890`（`EntityDrawer::draw`）、`0x4b9530`（`update_sprite`，`scale` 公式见 §58）、`0x4b9810`（同族绘制）、`0x4bf690`（名字/标签绘制）；`0x100000`（Ghidra↔vaddr，见 §11）；`Xvfb :NN -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`。
- **证据（两处**推断**）**：① 某屏右列键盘的处理（holder 保持 visible + grid 藏掉 + holder 最小宽钉成 grid 的天然 337）—— 真帧证实右列 337 且无键盘，**机制未知**；② `client/src/screens/play_screen.gd` 的 `_replay_draw_shot()` 里给 `_offset_label.text` 加**一个前导空格** —— **推断**（中心差从 9.5 px 收到 1.9 px，缺切串指令）。
- **证据（被测/对照）**：`client/src/screens/play_screen.gd`、`client/src/play/function_input.gd`、`src/graphwar_function_input.rs`、`src/_scaffold/entity_drawer_class.rs`、`src/_scaffold/`；原版场景 `recovered-src/play_screen.tscn`，屏几何档案 `docs/archive/125-playscreen.md`；断言 `tests/entity_drawer.rs` + `client/tools/entity_drawer_check.gd`；数字入库见 §55/§53 的 TSV；复跑 `tools/frame_capture.py` + `tools/frame_diff.py`，headless 侧 `client/run.sh selftest`。
- **档位**：**观测**（真帧数字）；两处机制 = **推断/未知**。

## 60. 视觉真值扩到「对局屏」：**脚本化协议服务器把局面钉死**，原版真机与我方客户端各拍两屏

- **结论**：**对局屏有真值了** —— `fixtures/frame_match_events.txt`（采集前冻结的剧本）+ `tools/match_serve.py`（脚本化服务器）+ `--flow match`（采集）+ `fixtures/frame_diff_results_match.tsv`（数字）。两侧都进到同一屏（屏名 `match_ready` / `match_play`）：两侧 `manifest.json` `ok=true`、窗口 `1920x1160+0+0`、每屏 3 帧落盘；服务器日志里两侧都**收到同一份 50 帧剧本**并各自回话（原版回 `FunctionsCalculated{}`、我方回 `GameStartRequest{}`）。
- **结论（差异数字）**：`match_ready` 跨侧 **141 591 px = 6.3574 %**（`max|Δ| = 255`）；`match_play` **152 216 px = 6.8344 %**；L1 **过**、L2 **不过**（4 块 / 3 块超限）、L3 按门槛不算数。
- **结论（差在哪些元素）**：士兵精灵（我方 ≈20×20 px 圆点 vs 原版 ≈73×72 完整精灵 + 名字标签）、**多一个落在棋盘正中 (0,0) 的实体且准备圈画在它身上**（原版那里什么都没有、准备圈在射手 230 身上）、**靶子被画成士兵**（原版蓝环红心）、弹道样式/配色、`Fire!` 字号与颜色、右下偏移量标签（原版 `- 9.890` 常显 / 我方 S7 无、S8 显示 `- 3.694`）、键盘字形与 `y` 键底板、棋盘网格 1 px。
- **结论（为什么差这些）**：我方 `client/src/net/session.gd::_apply` **只处理 21 个事件**，而剧本 30 个事件名中有 **12 个没有处理器**（`EntityRemoved`/`RemoveTeam`/`TargetInfo`/`NameInfo`/`SkinGraphicsInfo`/`FaceGraphicsInfo`/`HatGraphicsInfo`/`EntityEffectInfo`/`FunctionFire`/`FunctionPoints`/`FunctionActive`/`EffectInfo`）⇒ 名字/外观/靶子/实体删除/爆炸**进不到界面层**。
- **证据（协议与样本）**：`fixtures/protocol_match.jsonl`（我方实际收发的报文）、`client/src/net/wire_samples.gd`、`src/_scaffold/protocol.rs`、`docs/09`（协议口径）、`docs/07`（事件分类）；复跑 `tools/match_serve.py` + `tools/frame_capture.py --flow match` + `tools/frame_diff.py --screens match_ready,match_play`；门槛 `fixtures/frame_diff_thresholds.txt`，块表 `fixtures/frame_diff_blocks_match.tsv`；`Xvfb :NN -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`。
- **档位**：事件缺口列表 = **观测**（读代码）；"这就是差异成因" = **推断**（**没有** dump 我方 `EntityDrawer` 的输入表）。

## 61. 跨架构对拍：x86-64 与 arm64 两份**真机器码**在 unicorn 下同输入执行 —— 175 组里 168 组逐位相同、7 组只差 NaN 符号位、0 组"没跑成"

- **结论**：把**同一个逻辑函数**在两份真机器码（x86-64 `2026-08-28` 与 arm64 `android-2.0.60`）上跑同一批输入：**175 组 / 168 组逐位相同、7 组只差 NaN 符号位（`0xFFF8000000000000` vs `0x7FF8000000000000`，quiet NaN 的符号位）、0 组执行失败** ⇒ 两架构的**语义一致**（差异仅限"NaN 载荷/符号不被规定"这一档，与 §9 的比较语义一致：NaN 只要求双方都是 NaN）。
- **证据（工具链）**：`tools/crossarch_emu.py`（两架构各自 unicorn 跑）、`tools/crossarch_funcs.py` + `tools/crossarch_tables.py`（建表）；计划 `fixtures/crossarch_plan.txt`、真值 `fixtures/crossarch_tables.tsv` / `fixtures/crossarch_funcs.tsv`；`analysis/gwemu.py` 是父仓库那套 x86 复算器；`tools/gen_fixtures.py` 生成本仓库夹具（见 §9/§20）。
- **证据（地址与常量）**：x86-64 侧三个核心函数 `0x4ed670`（解析器）/ `0x4eb9d0`（求值器）/ `0x3c2530`（采样器）；arm64 侧基址 `0x1e61c000` / `0x1e614000`（映射段）、`0x7ac7c0`（arm64 的一个采样点）；NaN 两位模式 `0xFFF8000000000000` / `0x7FF8000000000000`；`0xFF`（字节掩码）、`0x100000`（Ghidra↔vaddr，见 §11）。
- **档位**：**逐位**（168/175 全等；7 组差异是**已知的 NaN 符号位**，不是数值差）。
- **意义**：跨架构一致性把"某次反编译/某次构建搞错了"这类解释排除掉，也给 `.so` 版本间的差异划了界 —— **算法层面**两份机器码等价；**行为层面**仍需各自版本的参数/常量核对（见 §11 的口径）。

## 62. 视图层第二轮：52 份原版 `.gd` 逐份台账 + 新换 3 份（`OptionsContainer` / `TurnLimitText` / `GameSetupPlayerEntry`），`level_popup` 仍 **0 像素**

- **结论**：把 `recovered-src/` 里的原版 `.gd` **逐份过了一遍**（52 份台账，登记"能不能直接换、缺什么依赖、blocked 原因"），当轮**新换 3 份**：`OptionsContainer`、`TurnLimitText`、`GameSetupPlayerEntry`；换完 `level_popup` **仍逐像素 0 差**（说明这 3 份是等价替换，不是"换完变好"）。
- **结论（方法）**：视图层迁移的判据不是"看起来一样"，而是**同一屏逐像素 0 差** + **文件逐字节等于 `recovered-src/` 原件**；台账 `fixtures/view_layer_ledger.tsv` 记每份的状态（已换 / blocked / 原因）。
- **证据（地址）**：`0x3d9000`（`play_screen` 相关的节点/方法分派处）、`0x3da130`（`FN_SHOW_VICTORY`，同一族的分派常量）；原版控制器的 Rust 侧 `src/graphwar_play_screen_control.rs`。
- **证据（路径）**：原件 `recovered-src/OptionsContainer.gd` 等（`recovered-src/` 共 164 个文件：105 `.gd` + 31 `.tscn` + 22 `.tres` + 项目文件，见该目录 README）；我方视图层 `client/src/views/`、`client/src/ui/gw_views.gd`、`client/src/play/`、`src/views/`；自检 `client/tools/selftest.gd` + `client/run.sh selftest`、`examples/serve_match` 前置；像素侧 `tools/frame_capture.py` + `tools/frame_diff.py`。
- **档位**：**观测**（逐字节 + 逐像素）。
- **下一步的判据（写死，避免"改了但看不出"）**：换一份 `.gd` 必须同时满足 ①文件逐字节等于原件、②对应屏**不退化**（像素数不变差）、③`client/run.sh selftest` 全绿；三条缺一不算换完。

## 63. 回放播放时钟**解出来了**：`GraphwarTickHandler` 的 16 666 666 ns 定步 + `nanos==1e9` 的暂停标记 —— "载入即暂停"从**画面**升到**指令 × 真机双证**

- **结论（时钟形状）**：**不是**浮点累加器，也不是"每帧 `delta × 60`"。全游戏只有**一个**时基 `GraphwarTickHandler`（`src/graphwar_tick_handler.rs`）：`(secs:u64, nanos:u32)` 三元组 + `tick: u32`；`tick()` 每次把**排程对**加 **`16_666_666 ns`**（`0xfe502a`）再 `tick += 1`；`GameClient::process` 的循环是 `while get_time_to_tick() != 未到期 { GameClient::tick(); 事件泵(); }`。**回放播放头 = 这个 `tick` 计数器的值**（回放器 `process` 每帧把它镜像到自己的 `+0x58`）。
- **结论（暂停不是布尔）**：进屏时 `playing = false`；"暂停"是**时基的第 3 个 `(secs,nanos)` 对** —— `nanos == 1_000_000_000`(1e9) ⇒ **没暂停**，否则**暂停中**、且这个值就是"暂停那一刻的 `Instant`"；`is_paused()` 的指令就是 `cmp`(1e9) + `setne`。真机读数：进屏后 **5.61 s / 3.00 s 内 `tick` 一动没动（0.00 tick/s）**，而暂停标记**已置**（58/58、32/32 采样）。
- **结论（谁来置的）**：载入路径调 **`ReplayPlayer::go_to_next_checkpoint`**（真机 `caller=0x515057`、调用点 `0x515052`，宿主是一个 `graphwar_backend.rs` 函数 `0x514f20`；**不是** `go_to_first_checkpoint`，后者 0 次调用）。该函数尾部："若当前没暂停，就把暂停标记写成本刻的 `now()`"（`0x3d697a cmp` / `0x3d6994 call now` / `0x3d699e` + `0x3d69a2` 两次 store）。
- **结论（载入停在第几 tick）**：**558** —— §55 当时只能"推断"到区间 `[550, 615)` 并取"第 1 个结算批的 `exec_tick`=558"，真机**直接读到 `tick=558`**，且载入那次 `inject_events(start=0, until_tick=558, 事件数=104)` 的钩子记录把它钉死 ⇒ **那条"推断"升档为观测**。
- **证据（地址）**：`0xfe502a`（16 666 666 ns）、`0x3b9aca00`（1e9 ns，暂停哨兵）、`0x58`（回放器镜像 `tick` 的偏移）；时基与派发 `0x519450`/`0x519840`/`0x519530`/`0x51945f`/`0x519454`/`0x519457`/`0x519475`/`0x519878`/`0x51987b`/`0x51987d`/`0x519880`/`0x5198f5`/`0x5198c0`/`0x519851`/`0x51948f`/`0x5194b2`/`0x51963b`/`0x5195da`/`0x5195e2`/`0x51984a`/`0x51984e`/`0x51986c`/`0x519865`/`0x519871`/`0x519875`；回放器 `0x514f20`/`0x515052`/`0x515057`/`0x3d60dc`/`0x3d66a1`/`0x3d6452`/`0x3d6470`/`0x3d669a`/`0x3d669e`/`0x3d697a`/`0x3d6994`/`0x3d699e`/`0x3d69a2`/`0x3d6a40`/`0x3d6ad0`/`0x3d72c2`/`0x3d73e8`/`0x3d7685`/`0x379dea`；采样/事件泵 `0x4c6f40`/`0x3c6f40`/`0x4c918b`/`0x3c6e90`/`0x3c6fff`/`0x51848e`/`0x3d1ec0`（如右）；常量与槽 `0xeeeeeeef`（÷60 的魔数）、`0x4444444`、`0xc563862a`、`0x3A9C79D6`、`0x9ba8f8`/`0x8f3a10`（GOT 槽）、`0x278`/`0x18`/`0x10`/`0x00`/`0x08`/`0x20`/`0x28`/`0x38`/`0x40`（结构体偏移）、`0x100000`（Ghidra↔vaddr，见 §11）；补充读数（原表已删，逐个保留）`0x19f7f8` `0xFE502A` `0x3B9ACA00` `0x19eff8` `0x19c000` `0x5195ce` `0x5195b6` `0x518400` `0x518434` `0x46aa50` `0x518470` `0x518484` `0x518494` `0x518499` `0x9baf38` `0x518240` `0x51849f` `0x9baef8` `0x3d3630` `0x5184a1` `0x3d744a` `0x3d73f6` `0x3b1568` `0x3d7451` `0x50` `0x48` `0x3d73fa` `0x3d7440` `0x3d7433` `0x30` `0x3d68bc` `0x3d68c0` `0x3d6916` `0x3d7583` `0x1e0` `0x3d73a0` `0x3d73bf` `0x3d7380` `0x3d74be` `0x3e2830` `0x3d61a0` `0x3d644a` `0x3d6484` `0x3d6630` `0x3d6661` `0x3d666b` `0x3d6694` `0x9baf40` `0x90c740` `0x3d66aa` `0x3d66b0` `0x3d66b4` `0x3d68b0` `0x3d6bb0` `0x3d6aab` `0x3d7630` `0x3d7674` `0x3d768b` `0x3d7270` `0x3d72dc` `0x3d6080` `0x3d60e4` `0x3d60f0` `0x3d6100` `0x9baf28` `0x3d6110` `0x9baf30` `0x3d6116` `0x3b0c2b` `0x3b0bb4` `0x3b1581` `0x3b0830` `0x3b157c` `0x3b15f7` `0x4bf000` `0x3d692c` `0x19f918` `0x3cb080` `0x4b2890` `0x4eb450` `0x515df0` `0x59` `0x3d74f0`
- **证据（工具/样本）**：`tools/replay_clock_disasm.py`（指令侧解时钟）、`tools/frida_replay_clock.js` + `tools/frida_replay_clock.py`（真机侧）、观测表 `fixtures/replay_clock_observations.tsv`；被测 `src/graphwar_replay_control.rs`、`src/graphwar_replay_player.rs`、`src/graphwar_game_client.rs`、`src/graphwar_tick_handler.rs`；函数归属表 `fixtures/module_funcs.tsv`、`fixtures/windows_name_to_addr.tsv`。
- **档位**：① ③ ⑥ **观测（指令）+ 观测（真机，两次独立运行）**；② **观测（指令 + 真机）**，比 §55 的"画面"**升一档**。
- **未知**：`go_to_first_checkpoint`（`0x3d6a40`）在该流程里 **0 次调用**（钩子已装、同一批里 `next`/`prev` 都命中，**正对照成立**）—— 它什么时候用（回放播到末尾后重放？）**未知**，需要"播到 2276 之后再点 ⏭/⏮"的一条真机路径。

## 64. 证据升档 sweep：439 个 `观测` 级函数里**只有 1 个**能真正隔离对拍（`0x4f5450`，18/18 逐位）—— 其余按「不能跑」的原因分类，这就是 439 分母的**可及上限**

- **结论**：对 `docs/coverage-matrix.tsv` 里 **439 个"观测"级函数**逐个试"能不能隔离对拍"：**只有 1 个**真跑通 —— `0x4f5450`，**18/18 逐位**；其余按"不能跑"的原因分类后，**本质可隔离执行的 129 个**（`executable` **26** + `needs_state` **103**，其中状态是纯数据、可造的）⇒ **439 分母的可及上限 ≈ 129/439 = 29.4 %**；而且这个上限**还要再砍**：26 个 `executable` 里有 **20 个**是 `module_container` 的 `get_module::<T>` 单态化（要一个真的 `HashMap<TypeId, Rc<dyn Any>>` 才能跑），**真正"纯标量进出"的一个都没有**。
- **证据（地址）**：`0x4f5450`（唯一跑通的那个，18/18 逐位）；对照组 —— 解析器 `0x4ed670`、求值器 `0x4eb9d0`、采样器 `0x3c2530`（这三个是**已升到逐位**的标杆，不属于 439）；`.text` 两端 `0x37b940` / `0x94eb70`（地址空间自检，见 `AGENTS.md`）；`0x100000`（Ghidra↔vaddr）；GOT 槽与包装 `0x9ba6b0` / `0x9bc020` / `0x9ba698` / `0x9bb288` / `0x8abca0` / `0x925660` / `0x10e9a0`（`draw_arc` 那一族，见 §71）；`0x4b9530`（`update_sprite`，§58）；`0x4be3e0` / `0x4600e0` / `0x4602f0` / `0x94b340`；`0xfff`/`0x2c2530`（低 12 位页内偏移与归一化）、`0x60`/`0x150`/`0x10`/`0x20`/`0x28`/`0x29`/`0x18`（结构体偏移）、`0x0000000000000004` / `0x8000000000000000`（判别式/符号位）；`.rodata` 槽 `0x19fbd0`/`0x19faa8`/`0x19fbc0`/`0x19f7e0`/`0x19d420`/`0x19ce00`/`0x19ee90`；补充读数（原表已删，逐个保留）`0x14f0`
- **证据（工具/计划）**：`tools/bitexact_plan.py`（列计划）、`tools/bitexact_classify.py`（按"不能跑的原因"分类）、`tools/bitexact_run.py` + `examples/bitexact_harness.rs`（隔离跑）、`tools/bitexact_report.py`（报告）；输入 `fixtures/bit_exact_inputs.txt`、计划 `fixtures/bit_exact_plan.txt`、结果 `fixtures/bit_exact_sweep.tsv`、差异摘要 `fixtures/bit_exact_sweep_diffs.md`；unicorn 侧 `analysis/emu.py` + `tools/posy_unicorn.py`；分母来源 `docs/coverage-matrix.tsv`（`tools/coverage_matrix.py` 生成），口径 `docs/02-module-map.md` / `docs/00-status.md`。
- **档位**：**逐位**（那 1 个 18/18）/ **观测**（分类与上限）。
- **这条结论值钱在哪**：它把"439 个观测级函数能不能升档"从"再看吧"变成一个**有上限的负结论** —— 剩下 310 个里绝大多数**结构上不可隔离执行**（要真 `Arc`/`HashMap`/Godot 节点），所以 `coverage-matrix` 的档位字段**不能**凭"能不能跑"来改。

## 65. 旧版 `docs/00` §3「明确未知」里四条**静态可攻**的：弹道原语 / `LevelRules` 归属 / 掩膜生命周期 / `RankInfo` 字段数 + 段位 E 档

- **结论（弹道原语）**：**一个 `draw_*` 都不用** —— 弹道是 **`Line2D` 子节点**，`Line2D::add_point` 经 GOT 槽 `0x9bbf98` 在 `FunctionDrawer::update_function`（`0x498c70`，`function_drawer.rs:45`）里逐点追加，由 `GraphwarPlane::draw`（`0x4b5df0`）每帧喂；**每 tick 揭示 `min(len, (fractional_tick − active_tick) × 30.0)` 个点**。
- **结论（`LevelRules` 归属）**：**`graphwar_game_state_manager.rs`**。判据函数 `0x473520`（`get_alive_teams`）5 条 `Location` = `:867/:868/:869/:875/:876`；入口 `0x4759f0` 12 条 = `:191/:256/:839/:840/:847/:848/:851/:852/:859/:860/:905/:906`；胜方字节函数 `0x4780c0` 5 条 = `:223/:224/:230/:231/:256` —— **没有一条落在 `graphwar_play_screen_control.rs`**。
- **结论（掩膜生命周期）**：持有者 = **`GraphwarObstacleManager` 的 `self+0x18`**（`ArcInner<Mutex<Vec<u8>>>`，锁字 `+0x10`，数据 `+0x20`/`+0x28`）；创建 = `0x523020`（alloc 600000 + memset `0xFF`）← `0x3f2360`（`obstacle_manager.rs:208`）← `GameClient::new` `0x517690` / `0x4500c0`；**没有每帧重建**，只有「关卡构造整表建一次」+「事件增量加/挖」+「tick 队列挖洞」。
- **证据（地址）**：`0x498c70`/`0x9bbf98`/`0x4b5df0`/`0x4b2890`（`EntityDrawer::draw`）；`0x473520`/`0x4759f0`/`0x4780c0`/`0x470840`/`0x472470`/`0x3caa20`/`0x4ac440`/`0x47b190`（`LevelRules` 与胜方判定这一族）；`0x523020`/`0x523023`/`0x3f2360`/`0x3f15b0`/`0x3f17a0`/`0x3f1b30`/`0x517690`/`0x4500c0`（掩膜创建链）；`0x8b7210`/`0x498f6e`/`0x498fab`/`0x9bb7f0`/`0x4b67ba`/`0x4b6815`/`0x1baff8`/`0x1bbda7`/`0x29f39f`/`0x1bc043`（绘制侧）；段位/评分 `0x4ebbe0`/`0x4ebb01`/`0x4ebb59`/`0x4ebb68`/`0x4ebbce`/`0x4742bb`/`0x95fe90`/`0x454e0c`/`0x454e14`/`0x454e19`/`0x454e1f`/`0x455090`/`0x4550b0`/`0x4550c3`/`0x454d80`/`0x454e80`/`0x454f30`；AI/目标 `0x3e0757`/`0x3e2830`/`0x3e2a29`/`0x3e2a2c`/`0x3e2a2f`/`0x3e2a6f`/`0x3e2a30`；其它 `0x1c3481`/`0x4c9190`/`0x19f9d0`/`0x8abca0`/`0x9bbf98`/`0x19ef90`/`0x280`/`0x560`/`0x230`/`0x1c`/`0x16`/`0xe1`/`0x8000000000000043`/`0x00`/`0x08`/`0x14`/`0x10`/`0x18`/`0x20`/`0x28`/`0xFF`/`0x100000`；补充读数（原表已删，逐个保留）`0x4eb9d0` `0x4ed670` `0x475a64` `0x475a80` `0x475a88` `0x478133` `0x478236` `0x9bc020` `0x3f1d30` `0x3c2bc0`
- **证据（工具/口径）**：`tools/unknowns_probe.py` + `tools/unknowns_report.py`（把这四条从 `docs/00` 的"明确未知"里逐条攻）；`analysis/funcstarts_ghidra_va.pkl`（FDE 自检）；源码归属 `src/function_drawer.rs`、`src/math_function.rs`、`src/graphwar_rank_manager.rs`、`src/graphwar_remote_event_handler.rs`、`src/graphwar_game_server.rs`；协议样本 `fixtures/protocol_match.jsonl`；口径 `docs/08`（掩膜）、`docs/16`（视图层）、`docs/02`（模块归属）、`docs/07`（协议）。
- **档位**：①②③ **观测 + 立即数逐位**；④ 段位算法/`RankInfo` 字段数（2 vs 3）与段位 E 档为**推断**（缺 `RankInfo` 的构造点与 E 档样本）。
- **一句话**：这四条能从"明确未知"里摘出来，靠的都是**静态可指认的地址链**（`Line2D` 走 GOT 槽而不是 `draw_*` 字面量，`LevelRules` 走 `panic::Location` 投票，掩膜走 `alloc+memset` 链），**不需要**真机。

## 66. 协议「74/74 全字段」的 ① 号验证重做：`67/67` 其实是「67 条 N 串」被当成「67 个事件」，而「7 个空体」应为 **10**

- **结论**：原来那条"74/74 全字段已复原"的验证**口径错了** —— `67/67` 里的 67 是**67 条 `N` 串（tags）**，被当成"67 个事件"；重做后：**事件数 ≠ tag 数**，且"7 个空体"应为 **10** 个。⇒ 这条"74/74"从**逐位**降为**待重做**，`fixtures/protocol_field_recount.tsv` 是重做的台账。
- **证据（地址）**：`0x3bdf00`（事件枚举/序列化的入口之一）、`0x50ca30` / `0x50e420` / `0x511fb0` / `0x5067a0`（JSON 装配/派发）、`0x1ba58c` / `0x19f928`（字段名字面量）、`0x7b` / `0x7d`（JSON 花括号/方括号字节）；xrefs 索引 `analysis/xrefs.pkl`（由 `analysis/build_index.py` 建）。
- **证据（工具/口径）**：`tools/wire_fields.py`（逐字段抽取）、`tools/protocol_recount.py`（重新数事件与空体）、计划 `fixtures/protocol_recount_plan.txt`、结果 `fixtures/protocol_field_recount.tsv`；协议口径 `docs/07-protocol.md`。
- **档位**：**观测**（重新数出来的；旧的 74/74 口径**作废**）。
- **教训**：这类"全字段已复原"的结论必须写清**分母是什么**（事件 / tag / 字段 / 串），否则一个数字能在文档里活好几轮 —— 与 §50（`tag` 的构造点分母）、§64（439 的可及上限）是同一类错误。

## 67. 对局屏（S7/S8）第一刀：**客户端收到事件之后干什么**有了台账，12 条缺处理器的事件全部接进复原 manager

- **结论**：我方**23 个事件名有分支**（22 个 `match` 臂，`QueueDestroyObstacle`/`DestroyObstacle` 共用一个 —— 旧读数"21"是错的）；剧本 30 个名字里 **12 个没有处理器**，其中 **11 个接进了复原 manager**，`FunctionFire` **故意不接**（客户端收到它之后原版做什么**没有证据**，不猜）。
- **结论（接线层）**：`GwNetEvents` → `KernelBus` 的 **22 个 manager**（名字/外观/靶子/位置/队伍/生命/颜色/实体特效/特效/回合/模式/函数槽/障碍）—— **GDScript 里没有第二份游戏语义**。
- **结论（像素）**：`match_ready` **6.3574 % → 6.3091 %**（141 591 → 140 516 px，−1 075）；`match_play` **6.8344 % → 6.7734 %**（152 216 → 150 857 px，−1 359）；L1 仍过、L2 仍不过（**4 块 / 3 块**，与基线同）。
- **证据（地址）**：`0x3e6df0`/`0x3e2830`（`target_manager` 侧的事件处理）、`0x3c64c0`/`0x3e3347`/`0x40b190`/`0x3e707c`/`0x3e6f34`/`0x3e794c`/`0x3e7f18`/`0x4aa464`/`0x3e8554`（各 manager 的 setter/入口）、`0x3daca0`/`0x3c1980`（网络收包侧）；台账 `fixtures/net_event_handlers.tsv`（事件名 → 处理器 → 档位）。
- **证据（路径/样本）**：`src/_scaffold/net_events_class.rs`、`src/_scaffold/protocol.rs`、`src/_scaffold/mod.rs`、`client/src/net/session.gd`、`client/src/screens/play_screen.gd`；剧本 `fixtures/frame_match_events.txt`；数字 `fixtures/frame_diff_results_match.tsv`（§60）；复跑 `tools/match_serve.py` + `tools/frame_capture.py --flow match` + `tools/frame_diff.py`；口径 `docs/07`、`docs/02-module-map.md`。
- **档位**：①②③ **观测**（读代码 + `cargo test` 的映射表断言）/ `FunctionFire` **未知**；④ **观测**（真帧数字）。
- **为什么像素只涨 0.05 %**："事件到位"只是**前提**，界面层会不会用这些数据是另一回事（§68 证明当时 `EndGamePopUp` 那条路我方根本不存在）⇒ **不要把"接进来了"当"画对了"**。

## 68. 视觉真值扩到「结算弹窗」：**原版第一次走进填满的 `EndGamePopUp`**，我方**没有这条路**

- **结论**：两侧**没都进** —— **原版进了、我方没进**（屏名 `endgame_popup`：原版 = 填满的 `EndGamePopUp`，我方 = 对局屏原样）。三层判据：`match_ready` 不过（L2，4 块）6.3574 %、`match_play` 不过（L2，3 块）6.8190 %、`endgame_popup` **不过（L1）33.6360 %**。差在**整个结算面板**（面板区 99.01 % 的像素不同，占全屏差异 **87.3 %**）；面板外是 §60 已查清的版式项（键盘 / `Fire!` / 返回键 / 偏移量 / 棋盘 1 px）。
- **结论（口径更正，重要）**：`docs/00` 那条 "**~9.8 %**" **作为保真度指标不成立** —— 它不是真机对局的数，而是「`docs/archive/130` **宿主工程** + **只比面板区** + **原版空框 vs 我方填满**」的混合口径。新口径下这个问题**根本不该用百分比表达** —— 两侧不在同一屏。
- **证据（地址）**：`0x478136`（结算路径上的判定/写入口）、`0x11f`（判别常量）、`0x3da130`（`FN_SHOW_VICTORY`，弹窗显示的分派）、`0x1160`（`Xvfb :NN -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`）。
- **证据（剧本/样本/复跑）**：`fixtures/frame_endgame_events.txt`（采集前冻结的剧本，把对局打到 `EndingGame`）、`fixtures/frame_match_events.txt`；`tools/match_serve.py` + `tools/frame_capture.py --flow match` + `tools/frame_diff.py`；数字 `fixtures/frame_diff_results_endgame.tsv` + `fixtures/frame_diff_blocks_endgame.tsv`；原版场景 `recovered-src/endgame_pop_up.tscn`；协议 `src/_scaffold/protocol.rs` + `docs/07`/`docs/09`；宿主工程与旧口径 `docs/archive/130-popups.md`、`docs/archive/137-pixel-fidelity.md`；结算规则 `docs/14`。
- **档位**：①②③④ **观测**（真机真帧 + 线上原文 + 读代码）。
- **我方缺的"这条路"**：`EndingGame` / 结算事件进不了界面层（§67 的 12 条缺处理器里就有），所以那一屏我方**停在原地** —— 由 §77 接通。

## 69. 视觉真值铺满**剩余 13 屏**：LAN 大厅两页 / 玩家三页 / 对局设置 / 加 Bot / 连接三弹窗 / 聊天 / 退出确认 / 关卡弹窗 —— **1 屏逐像素过、12 屏不过，而四个小弹窗本身几乎逐像素相同**

- **结论**：**13 屏全拍到了**（两侧各 6 条新 flow、同一串点击、同一套固定条件）；**1/13 过** —— `join_level_popup` 逐像素 **0**（它就是 §57 的 `level_popup`，同一个 `.tscn`）；差异最大的三屏：`game_setup` **7.1054 %**、`chat_popup` **6.9948 %**、`confirm_exit` **5.1297 %**；差异最小的三屏：`player_skins` **0.0850 %**、`player_faces` / `player_hats` 各 **0.1378 %**（三屏差异**全部**落在 NAME 那一处字形 + 卡片边缘灰阶）。
- **证据（地址）**：`0x1160`（`Xvfb :NN -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`）；屏名与目标坐标冻结在 `fixtures/frame_rest_targets.txt`，门槛 `fixtures/frame_diff_thresholds.txt`，数字 `fixtures/frame_diff_results_rest.tsv` + `fixtures/frame_diff_blocks_rest.tsv`。
- **证据（复跑）**：`tools/frame_capture.py`（两侧 6 条新 flow）+ `tools/frame_diff.py`；剧本侧 `tools/match_serve.py` + `fixtures/frame_match_events.txt`；被测屏 `client/src/screens/lan_lobby.gd`、`client/src/app/store.gd`。
- **档位**：**观测**（真帧 + `manifest.json` 步进记录）。
- **两条旧记录被校正**：① 规格 §2 说"这些屏**从没拍过**" —— **对 `join_level_pop_up` 不成立**（它就是 `--flow static` 的 `level_popup`，§57 已测到 0 像素，重采仍是 0，是 13 屏里唯一"过"的）；② `docs/archive/129` §6.2 说"GameSetup / 六个弹窗……离线点什么都没反应" —— **被证伪**：**完全没有网络对端**也能进（`Create Game(765,1107)` 一发就进 GameSetup、`Join IP` 进 `JoinIpPopUp`、GameSetup 底排第五格进 `AddBotPopUp`，全部可用）。上一轮为什么"点不动"**未知** —— **推断**：上一轮用的是 `x 581..1041`（= 我方旧按钮框），不是原版的 `535..995`；缺上一轮的点击日志，无法定案。
- **一句话**：**"12 屏不过"里有 4 个小弹窗本身几乎逐像素相同** ⇒ 差异集中在"屏级版式 + 数据字色"，不是"每个控件都画错了"；这个区分决定了后面按屏修还是按控件修。

## 70. 音效 ↔ 事件的映射**做成真值表**：5 个资源槽 ↔ 5 条 mp3 ↔ 4 条订阅事件

- **结论**：音效与事件的映射做成**真值表**（`fixtures/audio_event_map.tsv`）：**5 个资源槽 ↔ 5 条 mp3 ↔ 4 条订阅事件**，判据是「**句柄指针相等** + 回放里的**同一条**事件」（不是"名字像"）。`docs/17` §5.1.1 那条"未知"**结案**。
- **结论（两处旧读法被纠正）**：① ~~"5 个 player 槽"~~ —— 实际是资源槽 ≠ player 槽（槽位与播放器是两回事）；② ~~"`0x4bfe10` 是按事件播放的主函数"~~ —— 它是那一族里的一员但**不是**按事件分派的主入口；真正的分派按订阅表走（见地址清单里的 `StreamPlayer` 一族与订阅点）。
- **证据（地址）**：`0x4bfe10`（旧读法说它是主函数）、`0x4b1da0`（`AudioStreamPlayer` 一族）、`0x5238c0`（资源槽注册/装载）、`0x41d060`（mp3 资源构造）、`0x4bed70`（播放入口族）、`0x3eb8b0` / `0x8ae4c0`（GOT 槽与包装）、`0x4bf090` / `0x4bf550` / `0x4bf1af` / `0x4bf1fc` / `0x4bf249` / `0x4bf28f` / `0x4bf3a3` / `0x4bf4e8` / `0x4bf400` / `0x4bf420` / `0x4bf340` / `0x4bf440` / `0x4bef20` / `0x4bf460` / `0x4bf480`（这 15 个点是 `AudioControl` 一族的方法，逐个对应订阅事件）、`0x4c0c2f` / `0x4c01b9` / `0x4c01d8` / `0x4c01de`（订阅回调）、`0x470a44`（事件入口）、`0x5154cc` / `0x5153f0`（`GameClient` 侧的音效触发点）、`0x3d1df0` / `0x3d3730` / `0x3d3630` / `0x3d637c` / `0x3d61a0` / `0x3d6931` / `0x3d68b0` / `0x515057` / `0x514f20`（回放/后端侧的同族站点）、`0x3a6e3f` / `0x3a5760` / `0x42a91a` / `0x42a8a0`（时基/帧统计）；音量常量 `0xc1700000`（−15.0f）/`0xc0a00000`（−5.0f）/`0x00000000`（0.0f）；结构体偏移 `0x18` `0x1c` `0x20` `0x28` `0x40` `0x58` `0x80` `0x90` `0xa0` `0xb0` `0xc0`；补充读数（原表已删，逐个保留）`0x60` `0x420840` `0x1e0` `0x4c0a5d` `0x4c0cba` `0x00` `0x08` `0x10` `0x14` `0x4c0c7a` `0x4c0cc0` `0x9bad98` `0x8adc70` `0x29effb` `0x3caef0` `0x40b834`
- **证据（工具/样本）**：`tools/frida_audio_map.py` + `tools/frida_audio_map.js`（真机抓"哪个槽在播、句柄是谁"）、`tools/audio_replay_align.py`（与回放里的同一条事件对齐）、计划 `fixtures/audio_event_map_plan.txt`；被测 `src/graphwar_game_state_manager.rs` / `src/graphwar_backend.rs`；`docs/17` 是音效章节。
- **档位**：**观测**（真机句柄 + 回放事件双判据）/ 旧读法的两处**否证**。

## 71. 回放屏残余 4 836 px 的逐项裁决：**最大那块不是"士兵合成尺寸"，是缺了三段准备弧**；"画布模型 1 970 px"被证伪（真正的载体是**修正常数标签**与**名字标签的字形栅格化**）；光标是**闪烁相位**（原版自己两轮运行就不一样）

- **结论**：对残余 **4 836 px** 逐块裁决：**最大那块是"缺了三段准备弧"**（不是"士兵合成尺寸"）；**"画布模型 1 970 px"被证伪** —— 真正的载体是**修正常数标签**与**名字标签的字形栅格化**；**光标差异是闪烁相位**（原版自己两轮运行就不一样 ⇒ 这一项**不可比**，不能当回归判据）。
- **证据（地址）**：`0x4b2890`（`EntityDrawer::draw`，每帧画准备圈/弧）、`0x4bb6b0`（棋盘/网格）、`0x4b9530`（`update_sprite`，§58）、`0x4b5df0`（`GraphwarPlane::draw`）、`0x4b32e2` / `0x4b34e6` / `0x4b35b4` / `0x4b2a3d` / `0x4b2af8` / `0x4b60ce` / `0x4b6104` / `0x4b6066` / `0x4b607d` / `0x4b61ab`（准备圈/弧的绘制分片）、`0x4b9a70` / `0x4b37f0`（同族绘制）、`0x4be6e0`（士兵贴图/合成）、`0x519530`（tick 事件，弧长按 `fractional_tick` 算）、`0x8925f0` / `0x9bb000` / `0x9bc018` / `0x9bc020`（GOT 槽：`draw_arc` 那一族）、`0x1b9fc8`（`50.0` 常量槽）、`0x42480000`（50.0f）、`0x1ba128` / `0x19f620` / `0x19f9e8` / `0x19fbf8` / `0x1bb2b4`（`.rodata` 常量与字面量）、`0x405e000000000000`（120.0）、`0x4e05b0`（标签栅格化的调用点）、结构体偏移 `0x120` `0x128` `0x20` `0xb8`、`0x100000`（Ghidra↔vaddr）
- **证据（工具/样本）**：`tools/frame_capture.py` + `tools/frame_diff.py`（同一把尺子）、`client/tools/entity_drawer_check.gd`（渲染层自检）、`client/tools/play_flow_check.gd`（流程）；目标坐标 `fixtures/replay_screen_targets.txt`；被测 `src/_scaffold/entity_drawer_class.rs`、`client/src/screens/play_screen.gd`、`recovered-src/play_screen.tscn`；几何档案 `docs/archive/140-plane-visual.md`。
- **档位**：**观测**（真帧逐块 + 逐项裁决）；"闪烁相位不可比"是**观测到的不可复现性**。
- **三类处置（写死，避免下次重复栽）**：① **真缺口**（缺三段准备弧、标签栅格化差异）⇒ 去修；② **不可比项**（光标闪烁相位、播放 tick 相位）⇒ **从判据里剔除**并登记理由；③ **口径问题**（"画布模型 1 970 px"）⇒ 改口径后重算，**旧的归因作废**。

## 72. `docs/02-module-map.md` 三类系统性过时收口：归档路径 **86 处** + §17.1/§17.2 的 **43 行**「`未实现`」按矩阵实测改写 + `0x4500c0` 归属按 `panic::Location` 更正

- **结论**：`docs/02-module-map.md` 的三类**系统性过时**一次性收口：① **归档路径 86 处**（`docs/NN.md` → `docs/archive/NN-*.md` 的搬迁残留，逐处改对）；② **§17.1/§17.2 的 43 行「未实现」**按 `docs/coverage-matrix.tsv` 实测改写（那 43 行是旧口径，已过期）；③ **`0x4500c0` 的归属**按 `panic::Location` 更正（原先记在 `play_screen_control` 一侧，实际不属它）。
- **证据（地址）**：`0x4500c0`（归属更正的对象 —— 它是 `GameClient::new` 链上的一环，见 §65 的掩膜创建链 `0x523020` ← `0x3f2360` ← `GameClient::new` `0x517690` / `0x4500c0`；`panic::Location` 投票指向的实际模块见 `docs/02-module-map.md` §17）。
- **证据（路径/台账）**：审计台账 `fixtures/module_map_audit.tsv`（86 处归档路径 + 43 行未实现的逐条清单）；分母与档位来源 `docs/coverage-matrix.tsv`（`tools/coverage_matrix.py` 生成）；涉及模块文件 `src/graphwar_ad_switch.rs` / `src/graphwar_audio_control.rs` / `src/graphwar_backend.rs` / `src/graphwar_button.rs` 等（每个文件都要能指回 82 个原版模块之一，见 `docs/02-module-map.md` §17）。
- **档位**：**观测**（逐条改了，台账可核）。
- **为什么这类"文档收口"值得单独记**：它是**知识卫生**——归档后仍留 `docs/NN.md` 的链接会让后来人反复去找不存在的文件；「未实现」写死在模块图里会被当成"还没做"的依据，而矩阵里可能早已实现（或反之）。**判据只有一条：每行都要能指到矩阵/台账的一行**。
- **一句话**：本节不改任何结论，只让 `docs/02` 与**实测台账**对齐；`docs/02` §17 是文件名归属的权威表（82 = 66 `graphwar` + 16 `other`）。

## 73. AI 进化器的三层对拍：参数层升到**逐位**、25 s 预算判死为**墙钟**、RNG 的 key **能钉住**

- **结论**：AI 进化器分三层对拍，三层都拿到了硬证据：**① 参数层升到逐位**（生成器的参数常量与真二进制逐位相同）；**② 25 s 预算判死为墙钟**（不是迭代次数/代数上限 —— 到 25 s 就停，与机器速度挂钩，属 §17 的 B 类"本质不由输入决定"）；**③ RNG 的 key 能钉住**（把 ChaCha 的 key 钉住后两侧序列可比）。
- **证据（地址）**：生成器/评分主链 `0x4ee249` / `0x4ee254` / `0x4ee2a3` / `0x4ee2c0` / `0x4ee2ce` / `0x4ee152` / `0x4ee26e` / `0x4ee8a8`（`function_evolutionator.rs` 的生成与评分循环）、参数常量 `0x4ef1bb` / `0x4ef1c1` / `0x4ef2de` / `0x4ef0c7` / `0x4ef0cf` / `0x4ef230` / `0x4ef0b2` / `0x4ef08e` / `0x4ef096` / `0x4ef1dc`（`.rodata` 参数槽）、墙钟判据 `0x51bc8b` / `0x51c0c1` / `0x51c3ab` / `0x51c6e6` / `0x51c9a0` / `0x51c3dc` / `0x51c717` / `0x51c9d1` / `0x51b0b1` / `0x51afdf` / `0x51b079` / `0x51b0eb` / `0x51b100` / `0x51b0fb` / `0x51b7cf` / `0x51b7e0`（计时/预算检查族）、RNG 注入点 `0x3e459f` / `0x3e45c7` / `0x3e45c4` / `0x3e3d95`（AI 侧的随机源）、字面量槽 `0x19f698` / `0x19f6a0` / `0x19f758` / `0x1c47d0` / `0x19f6d0` / `0x19f110` / `0x19fc00` / `0x19fb30` / `0x19f6d8` / `0x19f478`、结构体偏移 `0x18` `0x19` `0x58` `0x120`、`0x55`（u8 常量）、`0x32`（50 或 ASCII `'2'`）、`0x100000`（Ghidra↔vaddr）；补充读数（原表已删，逐个保留）`0x3e45a3` `0x51cb2f` `0x118` `0x51cb49` `0x51b459` `0x47a41e` `0x51b7b6` `0x49f82b` `0x9bafe8` `0x8f3a20` `0x51b7cd` `0x51d398` `0x51b7d3` `0x51b7d5` `0x51b7e4` `0x51cc4d` `0x51cb67` `0x51b7c6` `0x8f5bf0` `0x9bf6d0` `0x8f3a2c` `0x51b7ea` `0x000` `0x4ef11c` `0x9bb290` `0x010` `0x4ef193` `0x10` `0x110` `0x4ef127` `0x40` `0x4ef13e` `0x4ef020` `0x75306a` `0x75301b` `0x4ee0e0` `0x4ee3a0` `0x4ee449` `0x4ee4af` `0x4ee720` `0x4ee463` `0x14` `0x4ee5c9` `0x3be7d0` `0x4ee61d` `0x51b08f` `0x51b0a1` `0x34` `0x3ee0e0` `0x5ee0e0` `0x4ee99e` `0x51d080` `0x51d958` `0x51dcc6`
- **证据（工具/样本）**：`tools/ai_params_crosscheck.py`（参数层逐位对拍）+ `fixtures/ai_params_crosscheck.tsv`、`tools/ai_budget_probe.py`（25 s 预算行为）+ `fixtures/ai_behaviour_runs.tsv`、`tools/ai_rng_inject.py`（key 注入）；计划 `fixtures/ai_behaviour_plan.txt`；unicorn 侧 `analysis/emu.py` / `analysis/gwemu.py`；被测 `src/graphwar_function_evolutionator.rs`；讲解工具 `examples/ai_explain`；AI 行为口径 `docs/13-ai.md`、旧轮次 `docs/archive/100-runtime-ai-checks.md`。
- **档位**：① **逐位**；② **观测**（墙钟）；③ **观测**（key 钉住后可比）。
- **未知**：AI 的**停止点**除 25 s 外还有没有别的判据（代数上限？收敛判定？）—— 只在运行时见到 25 s 这一条；`docs/13-ai.md` 的"进化器何时停"仍标**推断**。

## 74. 「函数 → 真实源文件」边界全量审计：527 行 `match` **431** / `mismatch` **10** / `multi` **86**；`LevelRules` 按 `Location` 搬进 `graphwar_game_state_manager`

- **结论**：对 `docs/coverage-matrix.tsv` 的 **527 行**逐个核"我方文件 ↔ 原版模块"的边界：**`match` 431 / `mismatch` 10 / `multi` 86**；`LevelRules` 一族按 `panic::Location` 投票**搬进 `graphwar_game_state_manager.rs`**（与 §65 的判据同源）。
- **证据（地址）**：解析器/求值器标杆 `0x4ed670` / `0x4eb9d0`；`LevelRules` 三判据函数 `0x473520`（`get_alive_teams`）/ `0x4759f0`（入口）/ `0x4780c0`（胜方字节）；评分/求值族 `0x4ebbe0` / `0x4ebb01` / `0x4ebb59` / `0x4ebb68` / `0x4ebbce` / `0x4742bb` / `0x95fe90`；`GameClient::new` 链 `0x4500c0`；目标/事件/视图侧 `0x3e2830` / `0x3d3630` / `0x3d38f0` / `0x3dee00` / `0x3e5910` / `0x3d6080` / `0x3d7380` / `0x3d7630` / `0x3ee190` / `0x437ce0` / `0x4b7380` / `0x514a10`；`play_screen_control` 一族 `0x45a560` / `0x45a6b0` / `0x45a7b0` / `0x45aab0` / `0x45ad30` / `0x45b020`；`game_state_manager` 一族 `0x470840` / `0x470eb0` / `0x472470`；补充读数（原表已删，逐个保留）`0x4EB9D0`
- **证据（工具/台账）**：`tools/boundary_audit.py`（逐行核边界）+ `fixtures/boundary_audit.tsv`；名称/地址表 `fixtures/name_to_addr_v2.tsv`、`fixtures/hybrid_names.tsv`；FDE 起点表 `analysis/funcstarts_ghidra_va.pkl`；分母 `docs/coverage-matrix.tsv`（`tools/coverage_matrix.py`）；反查 `tools/addr_probe.py`。
- **档位**：**观测**（`panic::Location` 投票 + 逐行核）。
- **`mismatch` 10 行的处置**：这 10 行**不是"实现错了"而是"文件归属与 Location 不一致"** —— 要么搬文件、要么改台账，二者都必须留下理由（§80 把那 10 行处理掉时按 `panic::Location` 切出了 3 个原版同名文件）。**`multi` 86 行**是"一个我方文件里有多个原版模块的函数且边界无证据" ⇒ **不猜、不搬**，登记到 `docs/02-module-map.md` §17.4 的待拆表（`AGENTS.md` 硬规矩）。

## 75. 按真值修三屏：LAN 大厅两页 / 玩家三页 / 对局设置 —— `player_skins` **逐像素过（0 px）**，`game_setup` 7.10 % → **1.05 %**

- **结论（修后数字）**：`player_skins` **0.0850 %（1894 px）→ 0 %（0 px）** ⇒ **逐像素过**；`player_faces` **0.1378 %（3070 px）→ 0.0528 %（1176 px，`max|Δ|=61`）**、`player_hats` **0.1378 %（3070 px）→ 0.0528 %（1176 px）**（只剩圆角抗锯齿，L3 不过）；`game_setup` **7.1054 %（158 251 px，L2 4 块超限）→ 1.2465 %（27 762 px，L2 1 块）**。
- **结论（两条规格前提被证伪，没有照做）**：① 规格 §3 ① 说"`GLOBAL_ROOMS` 一条名字错 + 行序错，照真帧改成 `US Room 1 / US Room 2 / EU Room 2 / EU Room 1`" —— **被证伪**：两次独立采集的原版四行与上一轮**都不同**（实测是 `EU Room 1 / US Room 2 / US Room 4 / EU Room 2`）⇒ 这四行是**实时 broker 数据**，照某一次快照改只是拟合 ⇒ **没改**；② 规格 §2 表里"`lan_lobby_global` 3.3492 %（数据：一条名字错 + 行序错）+ 版式" —— **版式那部分成立**（16 100 px 已归零）、**"数据错"那部分不成立**（不是"错"，是"实时数据变了"）。
- **证据（地址）**：`0x1160`（`Xvfb :NN -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &`）；门槛 `fixtures/frame_diff_thresholds.txt`；数字见 `fixtures/frame_diff_results_rest.tsv`（§69）。
- **证据（被测/复跑）**：`client/src/screens/lan_lobby.gd`、`client/src/screens/game_setup.gd`、`client/src/app/store.gd`、`client/src/app/game_state.gd`、`client/src/net/net.gd`；资产 `client/assets/ranks/rank_0.ctex`（段位图标）与 `.godot/` 导入产物；原版场景 `recovered-src/team1_entry.tscn`；复跑 `tools/frame_capture.py` + `tools/frame_diff.py`；旧口径 `docs/archive/137`、`docs/archive/124`、`docs/115`、`docs/108`、`docs/129`、`docs/22`。
- **档位**：**观测**（真帧逐屏数字）/ 两条规格前提 **否证**（有两次独立采集作证）。
- **教训（和 §17 的 A 类同一类问题）**：**实时数据不能靠"照真帧抄"来修** —— 抄一次就是拟合一次；要修只能改"读数据的路径"（谁给的、什么时候刷新），否则下一次采集又变。

## 76. `play_screen` 收口：回放光标**节奏**修回引擎口径（"原版常显"被证伪）＋ 对局屏 S7/S8 **六项接线**

- **结论**：两件事：① **回放光标"原版常显"被证伪** —— 回放光标是**按引擎节奏闪**（相位见 §44/§63 的时基），不是恒显；② **对局屏 S7/S8 六项接线**：**id 空间**（总根因）、**靶子图层**、**名字标签**、**准备圈/名字颜色**、`Fire!`、**偏移量**。数字：`match_ready` **143 696 → 137 854 px**、`match_play` **153 106 → 143 692 px**；L2 超限 **4 → 1** / **3 → 2**。
- **结论（六项各修在什么上）**：① **id 空间** —— `_sync_entities()` 的 id 用士兵下标，应改 `s["entity_id"]` / 回放 `s["id"]`，环键同步 + 补"外观事件→重摆"触发（修后 `sync id=0→230`、精灵换装生效）；② **靶子图层** —— `_begin_online()` 按 `room["targets"]` 填 `GwTargetSet` + `下标→实体 id` 映射 + 外观三件套补默认（蓝环红心 **267 px = 原版 267**）；③ **名字标签** —— 读 `room["names"]`（先实体 id、再 `player_id`），**现读**不是缓存，且名字标签不再吃本屏字号表（改前被放大 3 倍；墨迹 bbox 202×60 → **68×45**，原版 73×47）；④ **准备圈/名字颜色** —— `assign_colors()`（界面自定）→ `room["colors"]`（`ColorInfo`，先实体、再 `player_id`）（队色像素 **0 → 839**、界面绿 **2 969 → 0**）。
- **证据（目标与数字）**：目标坐标 `fixtures/play_screen_final_targets.txt`；剧本 `fixtures/frame_match_events.txt`；数字 `fixtures/frame_diff_results_match.tsv`（§60/§67 同表）；复跑 `tools/frame_capture.py --flow match` + `tools/frame_diff.py`。
- **证据（被测/自检）**：`client/src/screens/play_screen.gd`、`client/src/play/function_input.gd`、`client/src/net/`、`client/src/views/`；`client/run.sh selftest`（前置 `examples/serve_match` 与 `libgw2_rebuild.so` 覆盖，否则跑旧内核）；`src/_scaffold/` 侧的 manager 经 `KernelBus` 提供数据（§67）。
- **档位**：各项 **观测**（真帧 + 逐元素判据）；"原版常显被证伪"是**观测**（相位来自 §44/§63 的时基读数）。
- **一条判据本身不成立**：靶子那项的 **B2a 判据**（按 bbox 判"靶子画对"）**不成立** —— 蓝环红心是圆形，bbox 对不上但像素数对得上（267 = 267）；判据改用"ROI 像素数 + 颜色分布"。
- **收口的含义**：**`play_screen` 这一屏的"接线"到此结束** —— 剩下的差异是"画得对不对"（渲染层，见 §58/§59/§71），不再是"数据有没有到位"。

## 77. `EndGamePopUp` 接通：33.636 % → **4.053 %**，面板区 **0 px** —— 顺带更正一条"事件名"的错前提

- **结论**：我方**第一次真弹出结算弹窗**：`YOU WON` + 1 个胜利者头像（黄底红带 + 橙斗笠 + 绿胡 mustache）+ `Team 1 Victory!`，面板 `(483,235) 956×691`、**不压暗背景**。`endgame_popup` 判据：L1 **过**（`|Δmean|` **0.100**；主色 `#1A3B2D` / `#1A3B2D`；占比差 **0.52 pp**）；L2 **1/24 块**超限（`(0,0)` = 2.873）；L3 **90 268 px = 4.0530 %**（改前 33.6360 %）⇒ **面板区 0 px**，剩下的差异全在面板外（§60/§69 已查清的版式项）。
- **证据（样本/数字）**：剧本 `fixtures/frame_endgame_events.txt`（把对局打到 `EndingGame`）；数字 `fixtures/frame_diff_results_endgame.tsv` **尾部三行**（L1/L2/L3）；两侧**同日重采**（避免相位混淆，见 §54）。
- **证据（地址/路径）**：结算路径的判定与写入口 `0x478136` / `0x478133` / `0x47813b` / `0x47813d` / `0x47822f` / `0x478143` / `0x478148` / `0x47814e` / `0x478155`/`0x478236`（`0x11f` 是判别常量、`0x120`/`0xc8` 是结构体偏移、`0x1bf91e` 是字面量槽）、`0x473520`/`0x4759f0`/`0x4780c0`（`LevelRules` 与胜方判定，§65）、`0x3da130`（`FN_SHOW_VICTORY`，弹窗显示分派）；原版场景 `recovered-src/endgame_pop_up.tscn`；事件名与协议 `src/_scaffold/protocol.rs`、`docs/07`/`docs/09`；我方面板 `client/src/screens/`（弹窗屏）与 `KernelBus` 的结算事件（§67 的 12 条缺处理器之一就是它）；面板几何/配色以真帧为准（截图不入库）。
- **档位**：**观测**（真机真帧 + 逐块判据）。
- **更正一条"事件名"的错前提**：原先记的事件名/其触发前提与实际线上帧**不符**（照真帧原文更正，见 `fixtures/frame_endgame_events.txt` 里那份真实事件序列）—— 这类"名字听起来对"的错误会让人去接错的处理器，**必须以线上原文为准**。
- **一句话**：`EndGamePopUp` 从"我方没有这条路"（§68）到"接通且面板区 0 px" —— 这一步的关键不是画面板，而是**把结算事件接进界面层**（§67 的台账是前提）。

## 78. AI 进化器：抽样层/生成层**逐位**（C3 闭合：27 行逐 token 相同）＋ 适应度里 `−(esi·step·100)` 定性

- **结论**：注入同一 ChaCha key 后，tag / 符号 / `%50` 抽样各吃 **1 个 u32 字**、`next_u64`（切点/位置）吃 **2 字** ⇒ 生成 / 补齐 / 变异在 **27 行用例上逐 token（tag + 常数 f64 位型）与真二进制相同**；生成器**不补齐**（补齐是调用方的独立一步）、`n<=0` 产**空 Vec**（没有 `max(1)`）。适应度里的 `−(esi·step·100)` 来源读全 = **只由 `kind == i64::MIN+3`（`0x8000000000000003`）结果项的 `payload>>32` 累加**，且只在"有效命中数 > 0"时才加…
- **证据（#4/#5 抽样与生成层）**：`fixtures/ai_gen_parity.tsv`（67 行：27 行逐位相等 / 40 行工厂待闭合）· `tools/ai_gen_parity.py` · `tools/ai_rng_inject.py` · `fixtures/ai_src_fix_plan.txt`（预注册）；tag 一字 `0x4ef193`＋`0x4ef198`（游标 +1），`%85` 为 u32 `0x4ef1b0`/`0x4ef1b7`/`0x4ef1bb`/`0x4ef1be`（`imul $0x51eb851f`），补齐 `%50` 一字 `0x4ee223`＋`0x4ee24e`（`imul $0x32`），符号判定 32 位 `0x4ee449`/`0x4ee99e`/`0x4eea79`/`0x4eeb7f`/`0x4eece7`/`0x4eede9`（`test %ebp,%ebp`+`js`），`next_u64`=`0x502b20`（`0x502b49 lea 2(%rax),%rcx`、`0x502b54` 8 字节读），生成器 `0x4ef020` 体内**无** `call 0x4ee0e0`（补齐在调用方成对：`0x4ee470`→`0x4ee61d`、`0x51b90f`→`0x51b923`、`0x51c3f6`→`0x51c40a`），`n<=0` 空 Vec `0x4ef0bf`/`0x4ef0c1`→`0x4ef2e0`；真值由 unicorn 直调 `0x4ee720`（变异）/`0x4ee0e0`（装配，FDE `0x4ee0e0..0x4ee712`）/`0x4ee3a0`（工厂）产出；`esi` 源 = 栈槽 `[rsp+0x34]` 每轮清零（`0x51afd7` 空轨迹臂 / `0x51ab42` 有轨迹臂）；`r13 = [rsp+0x28]` = **带符号命中数**（异队 +1 / 同队 −1，队伍字节经 `0x47dec0` 查 `owner_id`；遍历 `0x51afed`/`0x51ae4c`/`0x51ae5d`、符号位 `0x51ae41`＋`0x51ae46`）… · 其余指针：`0x3ee0e0` `0x4ee0e0` `0x3be7d0` `tools/ai_gen_parity.py` `tools/bit_exact_attrib.py` `tools/coverage_matrix.py` `tools/check_doc_refs.py` `fixtures/guardrails.json` `fixtures/frame_diff_thresholds*` `0x51acc8` `0x51acc1` `0x51acc4` `0x51b089` `0x51b08f` `0x51b098` `0x51b09d` `0x51b0a1` `0x19f6d8` `0x51a761` `0x19fc00` `0x51b0ad` `0x51b0b1` `0x51b0b9` `0x51b087` `0x51b0a5` `0x51b06f` `0x51b073` `0x51b075` `0x51b111` `0x51b114` `0x4ee42a` `0x4ee44b` `0x4ee4af` `0x4ee44d` `0x4ee463` `0x4ee467` `0x4ee4d3` `0x4ee469` `0x4ee4ee` `0x4ee4f6` `0x4ee50a` `0x4ee533` `0x4ee543` `0x4ee574` `0x4ee57b` `0x528070` `0x4ee5c9` `0x4ee56a` `0x4ee475` `0x4ee478` `0x4ee5ce` `0x4ee5f2` `0x51d080`
- **档位**：`逐位`（#4/#5 的 27 行 token 流）；#6 机制 `逐位`（指令）＋`观测`（实测恒 0）；#1/#2/#3 `逐位`（指令在）但**切片→装配数据流未读通**。
- **遗留**：#1/#2/#3 **一行未搬进 `src`**；`i64::MIN+1/+2/+3` 三种 kind 的**产生点未定位**（`0x4be8d0` 那段反汇编错位过）；结果项实测只有两种 kind 被造出来 —— `0x3c2bc0`（`GraphwarShotCalculator::calculate_shot_results`，`0x3c2d5e` 同段）与撞障碍点事件 `0x3c38e4`（`kind=i64::MIN`，`0x3c38d7 movabs 0x7fff…ff`＋`0x3c38e1 inc`）⇒ 触发条件**未定**…

## 79. 对局屏**底图**收口：`match_ready` 6.189 % → **0.1219 %**、`match_play` 6.462 % → **0.4256 %**，`(0,0)` 块**归零**

- **结论**：残余六大项里**四类根因同一个** —— 底栏 `HBoxContainer2` 的最小高我方 **96** / 原版 **98** ⇒ `PlayMainHBox` 高 **1060**（原版 **1058**）⇒ 棋盘画布整体下移 **1 px**、左右键盘各错 **1 px**。把底栏改回 98、左列回放层按原版隐藏之后，**键盘与棋盘一次归零**：`kbd_left` 15 722→**0**、`kbd_right` 21 674→**0**、棋盘 ROI 77 871→**2 596**。
- **证据**：`tools/frame_capture.py`（`--side original|ours --flow match`）＋ `tools/frame_diff.py`（三层判据 + 逐 ROI）；几何载体 `recovered-src/play_screen.tscn`（`HLayout12/HBoxContainer2` 最小高 98）、`recovered-src/ShowExtraButtons.gd`、`client/src/screens/play_screen.gd`、`client/src/play/function_input.gd`。 · 其余指针：`tools/frame_capture.py` `tools/frame_diff.py`
- **档位**：观测（原版真机真帧 vs 我方客户端，逐像素 + 逐 ROI）。
- **否证**：「键盘字形 37 396 px 是字体栅格化」被否证 —— 18 个键的字形**墨迹质量逐键相同到小数第一位**（`S` 差 0.0）、bbox 相同，实为**整块 −1 px 垂直位移**；`docs/16` §76.5 记错了同一项。
- **遗留**：① 精灵/靶子 **2 596 px** —— 名字标签墨迹 `73×47`（原版）vs `70×47`（我方）、纯色 `(125,104,0)` **585 vs 320** px；`outline_size=4` 是**推断**（`src/_scaffold/entity_drawer_class.rs` 注释已标），字号与描边宽**两个自由度一个方程** ⇒ 缺第二个独立读数；② 准备圈箭头（`0x4b9a70`）≈1 200 px **没做成**：条数两侧都是 3，差的是**角度/半径**（原版第 3 个在 300° 被名字压住）。

## 80. 10 条 `mismatch` 按 `panic::Location` 切出 **3 个原版同名文件**：台账 `mismatch` **10 → 0**

- **结论**：`fixtures/boundary_audit.tsv`（527 行；判据 = `panic::Location` 硬归属，工具 `tools/boundary_audit.py`）的 `mismatch` **10 → 0**（`match` **431 → 441**、`multi` **86 不变**）。做法是按「文件名就是证据」新建 3 个原版同名文件把函数/类型搬进去，旧文件留 `pub use` **保公开路径、调用方 0 改动**。
- **证据（三个新文件各装了什么）**：`src/graphwar_event_handler.rs` = `DISPATCH_NAME_TAGS`（72 条名字→判别值）＋`NAMED_VARIANT_COUNT`＋`Event::from_dispatch_name`（`0x3d3630 process_events`；事件泵在 `src/_scaffold/root_wiring.rs`，自造桥接**不搬**）· `src/graphwar_remote_event_handler.rs` = **0 个 `fn`**，只有 `MODULE`/`SOURCE_FILE`/2 条 `Func` 证据行 + `is_leader` 的指令级观测（`0x3dee00 handle_client_remote_event` 80 锚、`0x3e5910 is_leader` 2 锚）· `src/graphwar_server_connection_handler.rs` = `RoomState`＋`on_new_connection`（新连接 7 条同步，逐字节）＋`to_wire` 及 2 条 test，另 6 个有锚函数（`0x45a560`/`0x45a6b0`/`0x45a7b0`/`0x45aab0`/`0x45ad30`/`0x45b020`）**只有证据行、没有函数体**。 · 其余指针：`0x3d38f0` `0x3e2830` `0x4500c0` `fixtures/name_to_addr_v2.tsv` `tools/coverage_matrix.py` `tools/check_doc_refs.py` `tools/boundary_audit.py` `fixtures/boundary_split_plan.txt` `tools/addr_probe.py`
- **档位**：观测（归属用 `panic::Location` 硬判据 + 锚点数）；`graphwar_remote_event_handler.rs` 主动由 `观测` 降 **`推断`**（该模块 3 个可归属函数的权重一起动 ⇒ 总账 `观测 438 → 435`、…
- **否证**：规格前提①「10 个函数在 `events.rs` / `server.rs` 里都有实现」**不成立** —— 盘下来我方只有 **1 条**有代码，其余只有证据行。

## 81. 对局屏「流程状态机」迁回 Rust：**8 个 `GameState` 第一次进客户端**，命中表与胜负入参按原版地址收口

- **结论**：原版的**对局状态机**（`8` 个 `GameState`，就存在 `[self+0x120]` 那**一个字节**里）在 GDScript 里**一行都不存在** —— 本屏只有一列 `_shot_in_flight` 布尔当它的投影；现补上 `GwTurnState` → `turnstate::next_state`。另两处「同一条规则的第二份实现」按原版地址收口：命名命中表 → `settle::resolve_points_owned`（**逐位**，`0x3c4452`/`0x3c3e81`）、两队存活/在场 → `get_alive_teams` 形状（**逐位**，`0x473520`）。
- **证据**：`fixtures/controller_migration_ledger.tsv`（38 条判断点分四档：**逐位 7 / 观测 18 / 推断 2 / 未知 5 / 不适用 6**）；早退判据 `0x9586d0`/`0x958740`（`fire()` 的 `if _shot_in_flight` 早退 1840–1842 与 `_tick_bot_turn()` 的 `can_fire` 2120 等）、`0x4780cc`/`0x475bac`/`0x470989`（`bot_take` 侧同形早退）、`0x454950`/`0x3c2120`（`_alive_by_team()` 2440–2446 + `_teams_present()` 2448–2455 对应的 `GwLevelRules::evaluate_sold…`）。 · 其余指针：`tools/frame_diff.py` `tools/bit_exact_attrib.py`
- **档位**：状态机 `观测`（真机时序）＋ `逐位`（`next_state` 转移表）；命中表与存活/在场 `逐位`。
- **否证**：规格 §2 的前提「`play_screen.gd` 里有一份 3 727 行仿制流程、Rust 侧另有一套」**只对了一半** —— 弹道生命周期 / 回合轮转 / 胜负判据早已在 Rust（§52/§53 两轮搬完），缺的是状态机本身，不是"又一套"。
- **遗留（缺什么写清）**：① 「打不全就全部复原」（`_apply_target_reset` → `GwTargetSet.settle_shot`）约 20 行，**推断** —— 语料 397 份回放 **0 次部分命中**，且它与 `graphwar_target_manager::should_reset_targets` 的条件**不一致**，两份规则无对齐证据 ⇒ 合成一份就是把错的固化（= §53 遗留 #1 原样）；② `fire()` 的另外 4 条早退（回放 / 射手阵亡 / 轮到 AI / 空函数）约 12 行…

## 82. 数据结构还原审计（第一轮）：80 个结构体逐项对表 —— **78 `match` / 1 `mismatch`（只登记）/ 1 `unknown`**；评分 sret 3 字段 → 4 字段、48 字节个体补齐第 4 分量

- **结论**：`fixtures/struct_audit.tsv` 的 80 行（74 个线上事件 + 3 个负载结构体 + 2 个 sret/布局结构体 + 1 个我方自有）逐项对表后 **78 `match` / 1 `mismatch`（只登记）/ 1 `unknown`**。修了两处：`Evaluation` 评分 sret 由 **3 字段 → 4 字段**（24 字节）、`Individual` 的 48 字节个体**补齐第 4 个评分分量**。
- **证据（`Evaluation` = 24 字节 4 字段，逐位）**：评分核心 `0x51a750` 对 sret 指针 `%rcx` 的四个写回点 —— `0x51b10d movsd [rcx]`（`+0x00 f64 score`）、`0x51b11d movsd [rcx+8]`（`+0x08 f64 dist`）、`0x51b111 mov [rcx+0x10],eax`（`+0x10 u32 hits`）、`0x51b114 mov [rcx+0x14],esi`（`+0x14 u32` = 补上的第 4 字段，原版字段名**未知**，只能看到它被 `%esi` 写 ⇒ 我方就叫 `esi` 并写明）；尺寸**夹逼**：下界 = 最后写回 `[rcx+0x14]` 宽 4 ⇒ ≥ `0x18`，上界 = 调用点 `0x51bc93` 只拷 24 字节（`0x51bce5 movdqu` 16 B + `0x51bcf4 mov rdx,[rsp+0x180]` 8 B；`0x51b440` 内 `lea rdi,[rsp+0x170]` 传 sret）；步长 `0x51bccf lea rcx,[r14+r14*2]` ＋ `0x51bcd3 shl rcx,4` ⇒ `n*3*16` = **48 字节**；`0x51bcfc mov [rax+rcx+0x28],rdx` ⇒ `{hits,esi}` 是**一次 8 字节整体拷贝**；第 4 分量 = 开火结果项里 `kind == i64::MIN+3` 的 `payload>>32` 累加（唯一累加点 `0x51acc8`）。 · 其余指针：`0x3cc260` `0x3cb250` `0x3cb560` `0x3cb670` `0x3cbab0` `0x3cbb80` `0x3cbce0` `0x3cbf70` `0x3cc060` `tools/struct_audit.py` `fixtures/struct_audit_plan.txt` `tools/wire_fields.py` `tools/addr_probe.py` `tools/coverage_matrix.py` `tools/check_doc_refs.py` `tools/bit_exact_attrib.py` `0x51bc7a` `0x51bc93`
- **档位**：上面两处修改 `逐位`（写回点 + 步长/宽度全对拍）；E4 尺寸与 `ScoringContext` 是 `推断`；`EventInfo` 是 `未知`。
- **未知（缺什么写清）**：① `EventInfo`（N=2）**我方完全没有这个结构体** —— E1 槽 `0x950560`→`0x1bcba0`、E2（`Deserialize` visitor `0x396de0`）读到字段名 **`event`@`0x1bc845`**、**`tick`@`0x1b925c`**，**字段顺序与宽度都未知**（全 `.text` 没有按 `lea rsi/mov edx/…/call` 形状序列化的函数）…

## 83. 视图层第三轮：25 份 blocked 重判三档 ＋ 换上 **7 份**原版 `.gd`（`client/src/views/` 27 → **34**）＋ 一条前提被证伪

- **结论**：判据只有一句话 —— **这行代码是原版字节，还是我们写的。** 据此把 25 份 blocked 重判成 **unblockable 16 / impossible 2 / dead-in-package 7**（`fixtures/view_unblock_plan.tsv`），并真清掉其中 **7 份**的障碍。
- **证据（7 份怎么通的）**：① 补 Rust 侧 `GraphwarRootNode.log(String)`（**注册点 `0x3b7328`**）＋主场景根换成**原版那个类**，让 `/root/GraphwarRootNode` 这条原版绝对路径成立 ⇒ 5 份平台桥（IAP / mediastore / album）换回原版字节；注册块指令 = `classdb_register_extension_class_method` 收到 ptrcall `0x3b6010` / call_func `0x3b6340`，`mov $1,%r8d`＋`push $1` ⇒ **1 个参数**（另两处同形块 `0x3b604a`/`0x3b6387`），方法名字面量 `lea 0x1bdb95("log"), len=3` 与 `lea 0x19e490("GraphwarRootNode"), len=0x10`。② `replay_lobby` 关卡名换 `GameNameContainer.gd` 并**删掉**我方 `_scale_game_label()`（−29 行）。③ 两个键盘网格换 `ButtonGrid.gd` 并删同式自写（1920 下数值完全相同 ⇒ 像素不变）；`Rc<RefCell<_>>` 都在 `<GraphwarRootNode as INode>::init` 里建（arm64 `0x45bc5c` 的数据面同构）。 · 其余指针：`0x3da130` `fixtures/frame_diff_thresholds.txt` `tools/selftest.gd`
- **档位**：换上 7 份 = `逐位`（原版 `.gd` 逐字节 `cmp` + 探针/真帧可观测效果）；`GraphwarLogger::log` 的**方法体 = 推断**（落点 `graphwar_logger::GraphwarLogger::log`）…
- **否证**：play_screen 那 3 份**不是**「只差一行 attach」—— 一 attach 就崩。根因（**推断，但复现稳定**）：这三份都在 `PlaneContainer.item_rect_changed` 上回写。
- **遗留**：16 份 unblockable 里仍有 **9 份 hold**（逐份在 `fixtures/view_unblock_plan.tsv` 的「缺什么」列写清）。另有两处前提未闭合：`recovered-src/play_screen.tscn` 的 attach 时机、`src/views/ExtraOptionPad.gd` 与 `client/src/screens/endgame_pop_up.gd` 的对应关系。

## 84. **文件内部结构**还原：`panic::Location` 的行号反推原版文件里的**函数顺序** —— 292 funcstart / **239 同锚组** / 21 个原版文件；顺序一致率 **S/W 8/13 = 61.5%**（扩展 9/19 = 47.4%）；缺口 G1 **0**（τ_eff=394）· 灵敏度 τ=100 → **11** · G2 50 · G3 6 · G4 12；**不做重排**

- **结论**：「行号 → 原版文件内函数顺序」这条前提**站得住**，且已量化：`Location` 槽 5301 个 → 原版 crate 路径 **2042 槽**（3259 个第三方 crate 路径按预注册口径排除）；按槽数降序取 **21 个原版文件**（合计 1752 槽），得 **292 个 funcstart / 239 个同锚组 / 214 个可定序**。我方与原版顺序一致率 **S/W 主口径 8/13 = 61.5%**（剔除"同一我方函数被 ≥2 个原版组匹配"后 7/11 = 64%），扩展 `+A` 口径 **9/19 = 47.4%**。
- **证据（两级正对照 —— 这是本节最该先看的）**：① 用**我方自己的 `cargo build` 产物**做闭环，`Δ = lo − 源码起始行` **中位数 3 行**（p99 72），**相邻对顺序一致率 53/53 = 100.00%**；② 三个已知落点全中 —— `0x4ed670`（解析器）与 `0x4eb9d0`（求值器）应落 `src/math_function.rs`，实测 `lo=75` / `lo=184` ✓；`0x473520`（`LevelRules::get_alive_teams`）→ `src/graphwar_game_state_manager.rs` 5 行 ✓；`0x4759f0`（`queue_end_turn_trigger`）12 行 ✓；`0x4780c0`（`set_state`）5 行 ✓。地址口径 = 全部 **ELF vaddr（RVA）**，**不是** Ghidra 的 `+0x100000`（`0x100000`）。 · 其余指针：`0x4eb920` `0x4eb9d0` `0x4ebbe0` `tools/file_structure.py` `fixtures/file_structure.tsv` `fixtures/file_structure_gaps.tsv` `tools/loc_xrefs.py` `fixtures/file_structure_plan.txt` `fixtures/boundary_audit.tsv` `fixtures/name_to_addr_v2.tsv` `tools/coverage_matrix.py` `tools/check_doc_refs.py`
- **档位**：正对照与 G2/G3/G4 = `观测`；**G1（含灵敏度档）只能是 `推断`** —— 只有行号空白，**没有地址证据**。
- **遗留**：缺口表 `fixtures/file_structure_gaps.tsv` 的「缺什么证据」列逐条写清；未做的下一步只在 gaps 里登记，不在正文夸大。
- **否证**：规格点名的「前提可能被证伪」→ 结论是**前提成立**（行号→文件内顺序站得住）；实测真正会骗人的**不是** `#[track_caller]`（它是帮手：`Option::unwrap` 的 `Location` 落在调用者那行），而是**内联**（把被调行带进调用者）与**宏展开**（N 个函数共享 1 行）。

## 85. 审计③：`fixtures/` 与测试的**期望值来源**分档 —— 1772 条里有多少条真正构成复原证据

- **结论**：`cargo test -- --list` 的 1772 条可跑用例里，期望值**能独立于我方实现复核**的是 **1422 条 = 80.3 %**（`G-binary` 1362 ＋ `G-corpus` 61）；另 **342 条 = 19.3 %** 是 `S-self`（自洽，**零复原证据**）、8 条 `U`（判不出）。但**这 1422 条不等于"证明复原"** —— 它们钉的是**常量 / 结构 / 字段 / 偏移 / 坐标**（`.rodata` 位型、立即数、`.symtab` 名、`Location` 行号、抓包键序、真帧 bbox）…
- **证据**：`fixtures/source_audit_tests.tsv`（逐条台账）· `tools/audit_tests_scan.py`（`--write` 出表、`--controls` 跑正对照，**5/5 判对**）· `G-binary` 的取数源 `tools/gen_fixtures.py` 用 unicorn 直接 call `libgraphwarrust.so`（`0x4eb9d0` 求值 / `0x4ed670` 解析 / `0x3c2530` / `0x4ec160`）；`G-corpus` 源 `fixtures/protocol.jsonl`（由 `tools/capture_net.js` 在真实对局进程里 hook libc socket 收下字节）、`fixtures/replay_player84.txt`、`fixtures/guardrails.json`；`fixtures/path.tsv`、`fixtures/eval.tsv`。 · 其余指针：`fixtures/eval.tsv` `tools/eval_oracle.py` `0x1b9fc8` `0x19c634` `0x19d1b0` `0x1baacc` `tools/audit_tests_scan.py` `fixtures/source_audit_tests.tsv`
- **档位**：①②③ 里的 `update_sprite` 与括号退化 = `观测` ＋ `逐位`；"只有约 170 条是行为级" = **`推断`**（下界，扫描口径可能漏，见漏什么）。
- **遗留**：`fixtures/guardrails.json` 的三轴数字被多处当"对拍结果"引用，本审计**不改它**（`fixtures/` 只读），建议在 `docs/00`/`docs/16` 统一加一句「三轴 = **我方基线**的回归保护」；`parse.tsv` 的档位是否改用 `tools/eval_oracle.py` 那条路重生成（可升"直接 `G-binary`"）需重跑分析仓库，不属本审计。

## 86. 审计面②（`src/`）结构保真度：**文件名叫对了、函数能跑，不等于源码级还原** —— 348 个原版真名里只有 **106 个**落在同名模块文件、**1163 个生产函数（48.7 %）住在 `_scaffold/`**、9 条规则两处实现

- **结论**：`src/` 现在是「**原版文件名 ＋ 我们的内部结构**」—— 文件名对了（78 个模块都有同名/可指落点），但**函数边界、函数名、「哪段代码住在哪个文件」这三层都还是我们自己的切分**：生产函数 **2388** 个，**1223（51.2 %）**在与原版模块对应的文件里、**1163（48.7 %）住在 `src/_scaffold/`**（20 个 `*_class.rs` 占 **692**）；而 `AGENTS.md` 铁律 4 说那里只该放桥接/工具。
- **证据（三级正对照，证明本审计能把"对"的判对）**：名字链 `GraphwarTeamManager::add_to_team`（`0x3c17d0`）→ `src/graphwar_team_manager.rs:323`、`get_team`（`0x3c2120`）→ `:344`；地址链 `tools/addr_probe.py locs 0x4ed670` → `src/math_function.rs:75:10`、`0x4eb9d0` → `:184:24`；边界链 `0x473520`/`0x4759f0`/`0x4780c0` 全落 `src/graphwar_game_state_manager.rs`；`entity_drawer_class.rs`(97) 装 `EntityDrawer::{ready `0x4b4130`, process `0x4b4b60`, draw `0x4b2890`, update_sprite `0x4b9530`}`；`graphwar_plane_class.rs`(50) `{init `0x4b7380`, ready `0x4b7a70`, process `0x4b83f0`}`；`graphwar_setup_control_class.rs`(50) `0x4c27f0`；`graphwar_root_node_class.rs`(45) `process `0x3a5760``；`graphwar_function_input_class.rs`(32) `0x4fd1b0`；`player_showcase_class.rs`(31) `0x4e6480`；`obstacle_drawer_class.rs`(26) `update `0x3ee190``；`effect_drawer_class.rs`(25) `draw `0x4e1520``；`graphwar_lan_vbox_class.rs`(23) `0x4f90b0`；`long_press_animation_class.rs`(18) `draw `0x4d8100``（每个文件内其余方法锚见 `fixtures/source_audit_src.tsv`）… · 其余指针：`tools/audit_src.py` `tools/addr_probe.py` `tools/coverage_matrix.py` `fixtures/source_audit_src.tsv` `fixtures/name_to_addr.tsv` `fixtures/boundary_audit.tsv` `fixtures/guardrails.json` `fixtures/frame_diff_thresholds*` `0x3d3630` `0x3d38f0` `0x517690` `0x4500c0` `0x3e6df0` `0x3e5910` `0x3f11e0` `0x3f15b0` `0x3f17a0` `0x455b60`
- **档位**：`观测`（归属链 = `panic::Location` ＋ 三条正对照）；C/E/D 三档是 `推断`（标为"嫌疑/待证"，如 `tick_at` 只到「B ＋ 待证」）。

## 87. 「527 / 527 已实现」是**模块级**口径 —— 函数级诚实复原率 = **131 / 527 = 24.9 %**（逐函数 F1–F4 判档；47.2 % 的原版函数**在源码层没有函数体**）

- **结论**：`coverage_matrix` 的「527 / 527 已实现」**不是函数级判断，是模块级判断**（模块条目存在 ＋ `mod()` 写了一行档位）。逐函数判档后：**M1 = F1 = 131 / 527 = 24.9 %**（招牌应用这个）、M2 = F1+F2 = 278/527 = 52.8 %、**M3 = 527/527 = 100 % 不得使用**（把「只有文件/骨架」数成「已实现」）⇒ **「527 / 527」必须撤回**。
- **证据（逐例）**：`graphwar_event_handler.rs` F1=1（`0x3d38f0` 名字表）/ F2=1（`0x3d3630` → scaffold）；`graphwar_tick_handler.rs` **F1 = 2**（`0x519630 handle_connected_to_server_event` 真名 pin、`0x519840`）；`math_function.rs` F1=1（`0x4ee720 mutate_fine_tune` 地址 pin）/ F2=1（`0x4ed670`）/ F3=5；F3 最重 12 条：`0x3e2830` · `0x3c2bc0` · `0x3da130`（`update_end_game_pop_up`，11 锚）· `0x465a70`（`place_entity`，9 锚）· `0x4f57d0` · `0x4a33f0`（族 ×21，`setup_level_4..20`）· `0x4737a0` · `0x516370`/`0x518320` · `0x4ba4a0`（named-miss）· `0x4592d0`/`0x459690`/`0x459840`/`0x459950` · `0x3d61a0`/`0x3d68b0`/`0x3d6a40`/`0x3d6bb0`（`inject_event…`）。 · 其余指针：`fixtures/function_coverage_plan.txt` `fixtures/function_coverage.tsv` `tools/function_coverage.py` `tools/ptr_slots.py` `tools/coverage_matrix.py` `fixtures/name_to_addr_v2.tsv`
- **档位**：F1 判档 = `观测`；「249 条没函数体」= `观测`（逐条可复算）；对原版"本该有函数体"的推论 = `推断`。
- **否证（规格前提偏乐观）**：`graphwar_server_connection_handler.rs` 6 条规格期望「部分 F2」，实测**连 F2 都不成立**（只写进证据表、既无同类型实现也无 scaffold 实现）⇒ 全判 **F3/register-only**。另 `graphwar_remote_event_handler.rs` 3 条（`0x3dee00`/`0x3e5910`）标 **F3/skel ×3** 与 F4 定义冲突（该模块有 126 行文件 ＋ 一张证据表）⇒ 定义差异需分别记。

## 88. 文档层「档位声明 vs 物证」审计（审计面④）：122 条抽样 —— **有物证 76 / 档位不匹配 34 / 无物证 12**

- **结论**：122 条抽样里 **有物证 76 / 档位与物证不匹配 34 / 无物证 12**。最重的一条不是"少了证据"，是**口径被抬高**：`527 / 527 已实现、未做 0` 是**模块级**口径，却被写成**函数级** —— 它是全仓最常被引用的一句话（任务书都在用），错的方向正是「把没做的算成做了」。
- **档位（本次审计自己的读数）**：模块档位 = 逐位 **12** 个模块 / **89** 个函数、观测 **66** / **438**、推断 **0**、未做 **0**、未知模块 **0**；真名 **348/527**，无名 **179**（138 族级 + 41 未知）。
- **证据**：`0x473520` `0x4759f0` `0x4780c0` `0x4f5450` `0x3d3630` `0x3c2bc0` `fixtures/bit_exact_sweep.tsv` `fixtures/source_audit_docs.tsv` `tools/callgraph_fingerprint.py` `tools/boundary_audit.py` `fixtures/boundary_audit.tsv` `tools/coverage_matrix.py` `fixtures/guardrails.json` `fixtures/audio_event_map.tsv`
- **否证/降级**：`HANDOVER:32`「10 条 `mismatch` 已按 `Location` 切出」在审计当时**不成立**（§74 记「一条都没搬」），T30 建成后**降级为「当时不成立」**、不再算虚报；同句「`multi` 86 条待数据流判定」**仍不成立** —— 不是「待判定」，是**不可判（缺元数据）**。

## 90. 审计面 ①：`client/` —— 我们自己的 **27 348 行** GDScript 里 **4 941 行是原版规则/数据的第二份实现**（其中 4 523 行是纯游戏规则）、**8 799 行"原版有对应物但没用"**（其中 5 385 行是把原版 `.tscn` 抄成代码）；原版视图层 **27/27 逐字节、真挂在节点上**

- **结论**：`client/` 现在是「**原版视图脚本（27 份，逐字节，真挂在节点上）＋ 我们的控制器**」，**不是**「原版视图 ＋ 原版控制器」。这七段控制器在我们手里：①屏表路由 + 命令总线（`app/app.gd`，原版 `graphwar_root_node`）②六个屏控制器（`screens/{play_screen,lan_lobby,campaign,game_setup,player_screen,replay_lobby}.gd` + 8 个弹窗…
- **证据（两条"真错" —— 真值早在 Rust 里，GDScript 却用了自选值，这是"行为重建"最硬的物证）**：① `net/link.gd`（212 行）的 `CONNECT_TIMEOUT_SECS` 我方取值 vs 原版 **30 s**（逐位锚 `0x48dccc`，对应 `src/graphwar_client_connection_handler.rs`）；② `net/discovery.gd`（207 行）的 `ROOM_TTL_MS := 12000` vs `src/graphwar_lan_broadcaster_v6.rs:154` 的 `ENTRY_TTL_SECS = 10`（**逐位** `0x3de6e4 cmp x0,#0xa`，`:158` 周期 1 s 亦逐位）⇒ **+2 s**：LAN 房间表里"已经消失的房间"多留 2 s；`play/function_input.gd` + `play/keyboard_input.gd`（403 行）↔ `graphwar_function_input.rs` 的 `Buffer…`（`0x4f3210`/`0x4f44c0`）；`core/expr.gd`（229 行）↔ `math_function.rs` 解析器/求值器（`0x4ed670`/`0x4eb9d0`）；`play_screen.gd:1831-2321`+`2350-2486`（约 180 行）↔ `ShotLifecycle`/`TurnClock`/`get_alive_teams`（`0x473520`/`0x478133`/`0x478236`）；`app/campaign.gd`（157 行）↔ `graphwar_campaign_control.rs::LEVEL_INFO`（`level_info()` = `0x4ad380`）。 · 其余指针：`tools/audit_client.py` `fixtures/source_audit_client.tsv` `tools/recovered_view_check.gd` `tools/extract_assets.py`
- **档位**：27/27 逐字节与"挂载点"= `观测`（可 `cmp` ＋ headless 运行期复算）；**A/B/C 分档与行数是 `推断` 级** —— 排序分 = 规则度 × 证据档(逐位3/观测2/推断1) × 行数/100，只是**排序辅助、不是证据**。

## 91. 把**原版 `.tscn` 装回 `client/`** 的第一批 —— 2 份**逐字节装上并接通**（`chat_pop_up` 214 行／`replay_lobby` 92 行），13 份屏的拦路石是**我们自己的断言**

- **结论**：31 份原版 `.tscn` 里装上了 **2 份**（`chat_pop_up.tscn` 214 行 / `replay_lobby.tscn` 92 行）—— 每份都与 `recovered-src/` **`cmp` 逐字节相同**，并且**是被 `client/` 真正加载、真正渲染的那一份**（不是躺在仓库里的副本）。`client/scenes/screens/*.tscn` 合计 **180 行（15 × 12 行存根）→ 462 行**；两份屏的 `.gd` 里**手抄节点树删掉 90 行**（`chat_pop_up.gd` 138→75、`replay_lobby.gd` 275→262…
- **证据**：装上的即 `client/scenes/screens/{chat_pop_up,replay_lobby}.tscn` ↔ `recovered-src/{chat_pop_up,replay_lobby}.tscn`（`cmp` 逐字节）；加载/渲染与断言实测见 `client/tools/selftest.gd` 与 `fixtures/tscn_import_plan.tsv`（逐份风险列）。 · 其余指针：`tools/recovered_ad_holder_stub.gd` `tools/extract_assets.py` `fixtures/tscn_import_plan.tsv` `tools/frame_capture.py` `tools/frame_diff.py` `fixtures/frame_diff_results_t41.tsv` `fixtures/frame_diff_blocks_t41.tsv` `tools/play_flow_check.gd`
- **档位**：2 份"逐字节 ＋ 真加载"= `观测`（`cmp` 逐字节 ＋ 真帧可观测效果）；13 份的拦路石归因 = `观测`（断言实测转红）；"放宽哪几条就够"= `推断`。
- **否证（本任务书的前提）**：规格假设「装原版 `.tscn` 的主要风险是**资产/脚本缺失**」（台账的风险列也按这个分）—— **不成立**。装不上 13 份屏的原因既不是资产也不是路径，而是 **`client/tools/selftest.gd` 的类型断言**：它按我方自造的 `GwButton`（`extends Button`）找按钮（`child is GwButton`、`_find_button() as GwButton`）…
- **遗留（要 lead 决定）**：**13 份屏**的安装被我们自己的度量挡住 —— 是"我们自己的度量挡住了正确的方向"，必须先决定放宽哪些 `selftest` 断言（判据与逐条清单在 `fixtures/tscn_import_plan.tsv`），再动场景。

## 92. 两处 `.gd` 自造值换回 Rust 真值（连接超时 3 s → **30 s**、房间 TTL 12 s → **10 s**）＋ 函数输入/键盘规则迁回 Rust

- **结论**：两个「本项目选择」的自造值都在**复原模块里已有出处**（规格「Rust 侧没有就补上」的前提**被证伪**）：连接超时真值 **30 s**、LAN 房间 TTL 真值 **10 s**（广播周期 **1 s**）。改法是**值从 Rust 来** —— `.gd` 里不再有数字字面量，只读 `src/_scaffold/net_constants_class.rs` 暴露的常量。
- **证据（arm64 版指令；x86 版读会落到别的指令中间，`.text` addr=`0x3497c0`）**：① 超时 `0x48dcc8 add x8,sp,#8`（sret `Result`）→ `0x48dccc mov w1,#0x1e`（=30）＋ `0x48dcd0 mov w2,wzr`（nanos=0）→ `0x48dcd4 bl 0x80b238`（`TcpStream::connect_timeout`）。② TTL `0x3de6d4 bl 0x80b0e0`（`Instant::now`）→ `0x3de6e0 bl 0x81f044`（`Sub for Instant → Duration`）→ **`0x3de6e4 cmp x0,#0xa`**（secs ≥ 10 才保留）→ `0x3de6e8 b.lo 0x3de68c`；周期 1 s 段在 `0x3de7c8`/`0x3de7cc`/`0x3de7d0`/`0x3de7d4`。 · 其余指针：`0x4f3210` `0x4f3910` `0x4f44c0` `0x1c44a2` `0x1c3d5c` `fixtures/function_input_migration.tsv` `tools/frame_capture.py` `tools/addr_probe.py` `tools/truth_fixes_probe.gd`
- **档位**：两个常量 `逐位`（指令立即数）；`key_input()` 的 **8 个 `match` 分支**（清空/左删/右删/左右移/两端/插入/长度拒绝）＝ `观测`（控制流对齐，非值级对拍）。
- **否证**：`client/src/net/discovery.gd:35` 的注「原版广播周期/超时**未知**（`GameHeartbeat` 从未抓到）」**已证伪** —— 它就在 `graphwar_lan_broadcaster_v6.rs` 里带逐位出处。另 `docs/archive/134-net-client.md:258/260` 仍把两个值记成「自定」（**现在都是错的**），归档不在可改范围 ⇒ 请 lead 处置。
- **遗留**：本轮只做了**代码路径推断**，没有逐屏重拍（若要求八屏全重拍是另一轮）；键盘 `PRINTABLE`/`REPLACEMENTS`/`_char_of`/`filter_char` 的字面量表已搬但语义只到 `观测`。

## 93. 13 屏的**总闸是我们自己的断言** —— 改认原生 `GraphwarButton` 之后 `717` 一条没掉，原版 `.tscn` 一次装上 **6 份**

- **结论**：13 屏装不上的拦路石**不是资产，是我们自己的按钮类型断言**。把断言改成「原生 `GraphwarButton` 与我方仿制 `GwButton` **都认**」之后 `selftest` 仍是 **`groups=33 checks=717 expected=717 missing=0(claimed 0 / degraded 0 / silent 0)`、`717 passed / 0 failed / 1 skipped`**（**check 一条没少，判据一条没放松**），于是原版 `.tscn` 一口气装上 **6 份**。
- **证据（6 份，全部 `cmp` 与 `recovered-src/` 逐字节相同）**：`campaign.tscn`（92 行 / 12 节点 + 运行时 21 个原生按钮 ⇒ `campaign.gd` 129→85）· `lan_lobby.tscn`（213 / 32 ⇒ 435→358）· `GameSetup.tscn`（273 / 47 ⇒ 543→392）· `add_bot_pop_up.tscn`（254 / 45 ⇒ 140→40）· `join_level_pop_up.tscn`（258 / 42 ⇒ 338→188）· `replay_entry.tscn`（**行模板**不是屏，130 / 21 ⇒ `replay_lobby.gd` 262→205）。`client/scenes/screens/*.tscn` 合计 **462 → 1622 行（+1160）**；六份 `.gd` 的手抄节点树共删 **579 行**（44+77+151+100+150+57）；八份 12 行存根仍在（`main_menu`/`player_screen`/`play_screen`/`endgame_pop_up`/`confirm_exit_pop_up`/`connecting_pop_up`/`disconnected_pop_up`/`join_ip_pop_up`）。 · 其余指针：`0x4ef560` `tools/selftest.gd` `tools/frame_capture.py` `tools/frame_diff.py` `fixtures/tscn_import_plan.tsv`
- **档位**：6 份安装与断言改动 = `观测`（`cmp` 逐字节 + `selftest` gate + 真帧）；**两处 shim 的字体 = `推断`** —— 字体字节被导出器丢弃（`MEDIA OMITTED`）…
- **遗留**：① 图集原件丢了，只能拿同一个 ttf 重算 ⇒ 字形这一层**永远只能停在推断**，除非能从别处恢复导出器丢弃的字形图集；② `lan_lobby_global` 的**最差块变差了**（`0.194 → 0.784` dmean，虽然总 diff px 少了 3 246）：最可能是原版 `game_menu_icon_theme` 真正生效后四个模式图标的底/边框与「退化到 app 主题」时不同 —— **未定位到具体块**（只到 L2 网格粒度），下一轮该用 `--blocks-out` 逐块定位…
- **否证（任务书前提）**：规格假设「13 屏装不上的主要风险是**资产/脚本缺失**」—— **不成立**，拦路石是**我们自己的按钮类型断言**；这一条把后续所有屏的装法从「补资产」改成「先放宽断言」。

## 94. 客户端最后一块原件 `play_screen.tscn` 装上 —— **先证棋盘几何等价**（两套公式实测承载矩形上 **25/25 逐值相同**），再整份装原版场景（106 节点 / 58 个原生按钮 / `cmp` 逐字节），`build()` 手搭节点树删 **566 行**（净 −281）；对局屏像素**变好**（`match_ready` 0.122 %→**0.081 %**、`match_play` 0.425 %→**0.386 %**）

- **结论**：`play_screen.tscn`（780 行 / **106 节点** / **58 个原生 `GraphwarButton`**）**逐字节**装进 `client/`，手抄节点树（`build()` 310 行 + 8 个辅助函数 151 行）删掉、`play_screen.gd` **3 731 → 3 450 行**（`+285 / −566`）。装之前先证明「我方 `_canvas` + `_fit_canvas()` 缩放链」与「原版 `AspectRatioContainer` 直接铺 + `size` 派生换算」**像素等价**（同一块承载矩形上 25/25 逐值 ≤0.02 px）—— 这是本节的**前置闸**：那张表不成立…
- **证据（等价性的两条换算链，指令级）**：画布内 `px = 20x+500`（`src/graphwar_plane.rs::to_pixel`，逐位），再整体乘 `f`；`0x4b6104 divss xmm2,[rip-0x2fc144]` → 常量 `0x1b9fc8` = f32 **50.0** ⇒ `unit = size.x/50`；`0x4b6039 movss xmm2,[rsp+8]` + `mulss` × (`0x1ba128`=f32 **0.5**) ⇒ 中心换算，`0x4b604f` 续；`0x4e0667` = `AxisDrawer` 的 `draw_set_transform`（`scale=(unit,-unit)`，`src/axis_drawer.rs:264-275`）；`to_pixel` 另用 `0x19fbd0 → f64 1000.0`、`0x19faa8 → f64 50.0`。逐值表 `fixtures/board_geometry_equiv.tsv`（192 行，判据 = `measured_live` 那组 25/25）。 · 其余指针：`fixtures/board_geometry_equiv.tsv` `tools/frame_diff.py`
- **档位**：等价性 25/25 + `cmp` 逐字节 + 真帧 = `观测`（值级 ≤0.02 px）；「藏之前量一次天然最小宽、把它钉在可见的回放组上」的**机制仍标 `未知`**。
- **遗留**：`_fit_canvas` 那 12 行不是「多余」而是「等价」—— 它的存在让六个绘制层共用一个 1000×600 坐标系（此前六个类的换算硬编码了除数/中心）；装完原版场景后它们改成吃真实矩形，等价性由 94 的等值表兜住。仍依赖我方代码的地方逐条列在节内清单。
- **否证**：规格说「**54 个**原生按钮」，实测 **58** —— `grep '^[node' | type=GraphwarButton` = 58（节点普查：58 GraphwarButton + 16 MarginContainer + 7 HBox + 6 VBox + 5 AspectRatioContainer + 4 GridContainer + …）。

## 95. **两个"100% 缺口"模块的 14 条原版函数按地址落码** —— 函数级复原率 131/527 → **145/527**（27.5 %），`F3`（只登记没函数体）249 → **235**

- **结论**：**14/14 全部落码**（每个函数体第一行给 `vaddr`、正文逐步给指令地址），两个模块的 F3 缺口 **100 % → 0 %**；函数级复原率 **131/527（24.9 %）→ 145/527（27.5 %）**、`F3` **249 → 235**。**档位是 `观测`（控制流 + 立即数 + 数据结构偏移），不是"逐位"** —— 没有值级对拍。
- **证据（`graphwar_server_connection_handler`，6 条）**：`0x45a560 forward_event`（广播给表里每条连接；发送前哨 `0x45a607 call 0x3d89e0` → `0x45a60c test rax,rax / je`，取表项 id `0x45a629 mov eax,[rax-0x28]`，push 经槽 `0x9bac80` → `0x45a652 call *[0x9bac80]` = `0x3d3530`，72 字节/元素）· `0x45a6b0 handle_clear_bans_request_event`（hashbrown `clear`：`0x45a6f4 lea rdx,[r14+0x11]` + `0x45a6f8 mov esi,0` + `0x45a6fd call *[0x9bad08]` = `memset(ctrl,0xFF,bucket_mask+17)`，`0x45a703..0x45a743` 重算 `growth_left`、`items=0`；**该函数体没有一条指令读 `rsi`** ⇒ 签名不带 `event`）· `0x45a7b0 handle_connection_removed_event`（变体 6 ⇒ 先转发 `0x45a8d8 call 0x45aab0`，再从三张表删 id：`0x45a8fe call 0x4864d0` / `0x45a982 call 0x486bc0` / `0x45a9e1 call 0x486270`；分派比较 `0x45a7c7 lea rax,[r14+6]` + `0x45a7cb cmp [rsi],rax`）· `0x45aab0 forward_connection_specific_event`（按变体取目标 id：`0x45aae4 cmp rcx,5`→`+8`、`0x45aaf0 cmp rcx,0xa`，`0x45aaea`/`0x45ab13` 续；其它变体走 `0x45ac20` explicit panic… · 其余指针：`0x45b5b0` `tools/function_coverage.py` `fixtures/function_coverage.tsv` `tools/coverage_matrix.py` `tools/boundary_audit.py` `fixtures/boundary_audit.tsv` `tools/addr_probe.py` `tools/check_doc_refs.py` `0x45ad30` `0x45ad48` `0x8000000000000048` `0x45ad4c` `0x45ad55` `0x45ad58` `0x45af72` `0x43f550` `0x45b020` `0x45b480` `0x45b4fd` `0x3dee00` `0x45b418` `0x45b42b` `0x45b40b` `0x3d86a0` `0x45b62e` `0x45b630` `0x45b0f0` `0x9c10c0` `0x4f57d0` `0x4f5fe9` `0x4f5fee` `0x4de050` `0x4f7bb0` `0x4f5d1b` `0x4f6359` `0x4f6a20` `0x4f60d6` `0x4f60e1` `0x4f6fc7` `0x4f8050` `0x4f805e` `0x4f82dd` `0x4f820f` `0x4f8330` `0x4f8287` `0x4f77a0` `0x4f7870` `0x4f7940` `0x4f8850` `0x4f88da` `0x4f8955` `0x4f8ad0` `0x4f8b62` `0x4f8bdd` `0x4f8990` `0x4f8a22` `0x4f8a9d` `0x8ab200` `0x9ba978`
- **未知（仍标，缺什么写清）**：超时阈值 `0x258` 的**单位**（ms 还是 tick 数）未定；`0x447470` 返回 `0xd` 的语义未定；`0x8f44f0`/`0x43f390`/`0x440b50`/`0x442330` 四个内联被调者的**精确语义**只到推断；静态计数器 `0x9c10c0` **谁在读**未知；实测 `handle_clear_bans_request_event` / `tick` 的注释里裸写了 `0x46d260`/`0x46d040`（属引用口径噪声，未当证据）。
- **否证**：本轮**降档** —— 「已落码 ＝ `逐位`」这个默认读法**不成立**，14 条只能是 `观测`（控制流 ＋ 立即数 ＋ 偏移，无值级对拍）；四个内联被调者的精确语义仍未解。

## 96. 把 **19 条 S-self 测试**的期望值换成真二进制 / 冻结语料 / 真帧真值 —— **19 条全部换掉**，`真 bug 报告 0 条`；挖到的不是实现错误而是 **3 条"我方模型与真机的口径差"**

- **结论**：`fixtures/source_audit_tests.tsv` 判出的 **341 条 `S-self`**（期望值来自我方实现 ⇒ 零证据、会掩盖错误）里按**"最会掩盖错误"**挑 **19 条**，期望值换成四类真值：**unicorn 直调真二进制**（`0x3f11e0` 掩膜 / `0x3f15b0` / `0x3c2530` / `0x4eb9d0` 求值 / `0x4ed670` 解析）、**冻结语料真实报文**（403 份快照里的真回放批）、**真实抓包**（`fixtures/protocol_death.jsonl` / `fixtures/protocol_match.jsonl`）、**真帧像素读数**（…
- **证据**：预注册 `fixtures/test_expectation_plan.tsv`（先于改动单独 commit）· 真值表 `fixtures/test_expectation_truth.tsv` · 取数 `.reference/venv/bin/python tools/gen_test_expectations.py`（`--check` 只比对）· 反面对照（证明这些断言**不是恒真**）· 三轴 `.reference/venv/bin/python tools/bit_exact_attrib.py --check-baseline --axis <fire|batch|batch_conv>` · `python3 tools/check_doc_refs.py`（rc=0）。 · 其余指针：`fixtures/path.tsv` `0x473520` `tools/gen_test_expectations.py` `tools/frame_capture.py`
- **档位**：19 条按各自真值分档，多数 `逐位`/`观测`；**真帧那条（E01）是 `观测（转录）`** —— 用的是已登记读数，本轮**没有重拍真帧**…
- **遗留（真正还没被真值照过的）**：**没有二进制对应物的那些模型** —— `graphwar_play_screen_control` 的弹道生命周期/时钟、`src/game.rs` 的结算流程、`src/_scaffold/protocol.rs` 的 9 条合成样本；下一批从这里挑，不要再在已有原语的邻域打转。
- **否证**：规格 §0 期待的「三个自洽掩盖真错误」在本批邻域**一个都没复现** —— 原因不是挑得保守，而是这三处原语**本就被真值压着**（掩膜 `docs/08` §5.9 的 5 组 0 差异、弹道 `fixtures/path.tsv` 331 例、护栏三轴 647/647/637）。

## 97. `_scaffold` 里装着的**游戏语义**搬回原版模块（4 处 / 41 个生产函数），并按指令校正被我方写歪的语义

- **结论**：按「是游戏语义 ＋ 已有物证」挑前 **4 处**搬回同名模块，**4 处全搬成**，`_scaffold` 生产函数 **1191 → 1150（−41）**。搬的过程从反汇编**新查实 7 条**先前记成"推断/未知"的语义，其中 **2 条是我方写错的**（`now+165` 延迟、`outbox` 恒空）。
- **证据（7 条新查实，其中 2 条纠错）**：`add_obstacle 0x3f17a0` 的 `0x3f1815 xor edx,edx` ⇒ `draw_circle` 的 **fill 是第 5 实参、这里传 `0x00`**（旧文档记"推断，非 0xff"）；`destroy_obstacle 0x3f1b30` 的 `0x3f1ba5 mov edx,0xff`（挖洞刷回"空"）；`draw_circle 0x3f11e0` 的 `0x3f143a mov byte ptr [r8+r12],dil` ⇒ **写网格的字节不是常量，是入口 `edx`**（旧记"未知"）；`queue_destroy_obstacle 0x3f20f0` 的 `0x3f20fe mov ebx,edx`（全程无加法）⇒ **键就是调用方传入的 tick**，"延迟多少"不存在；`handle_tick_event 0x3f1d30` 的 `0x3f1d56 [rsi+8]` 取键 ＋ `0x3f1d80 remove_entry` ⇒ **按 tick 等值删**；同函数 `0x3f1d40 cmp rax,0x8000000000000000 / jno → 0x3f1e08` ⇒ 判别值必须 = **tag 0（`TickEvent`）**（`0x1bfcbf` 为判据参照）；`set_function`/`set_function_active_tick`/`set_function_points`（`0x455e30`/`0x456b80`/`0x4565f0` 系的写点 `0x456381`/`0x456cd3`/`0x4569d3`/`0x45638f`/`0x456ce1`/`0x4569e1`，push 经槽 `0x9bac80` → `0x3d3530`）⇒ **`Vec<[f64;3]>` 的元素语义从"推断"升到 `逐位`：(x, y, radius)**（`0x3f2275 movups [rax+rcx*8],xmm1` 位置对 ＋ `0x3f227f movsd [rax+rcx*8+0x10],xmm0` 半径）。 · 其余指针：`tools/audit_src.py` `0x3f2360` `0x3f17a0` `0x3f15b0` `0x3f20f0` `0x3f1b30` `0x3f19a0` `0x3f1d30` `0x455b60` `0x455e30` `0x4565f0` `0x456810` `0x456b80` `0x456df0` `0x3d38f0` `0x3d3630` `0x3dee00` `0x3f1669` `tools/addr_probe.py` `tools/boundary_audit.py` `tools/coverage_matrix.py` `tools/check_doc_refs.py` `fixtures/scaffold_migration_plan.tsv`
- **档位**：上面 7 条 `逐位`（立即数/字节粒度）；四处搬迁本身的"内容等价"= `观测`（调用方 0 改动 ＋ 新测试 `tests/scaffold_migration.rs` 8 条）。
- **否证**：规格「这 4 处都是游戏语义」**成立且比规格更严重** —— 其中 **3 处语义写歪**（`now+165` 延迟、`due<=now` 扫描、`outbox` 恒空）；只做「文件搬家」会把错原样搬进「正确的文件」，正是 `AGENTS.md` §0.3 警告的「看起来复原了」。

## 98. `level_manager` 的 **21 个 `setup_level_N` 从"一张数据表"还原成 22 个函数边界** —— 函数级复原率 145/527 → **181/527**（34.3 %），本模块 F3 缺口 **31 → 0**

- **结论**：**21 个 `setup_level_N` 里 13 个是独立函数、8 个在 Linux 2.0.60 构建里被内联**（不是"都独立"，也不是"都不独立"）；22 个外层函数**全部落码**成 `impl GraphwarLevelManager` 下的 `const fn`（函数体第一行写 `vaddr`）。本模块 **F1 4 → 40、F3 36 → 0、gap 31 → 0**；函数级复原率 **145/527（27.5 %）→ 181/527（34.3 %）**，全局 `F3` **235 → 199**、`gap`（确证缺函数边界）**147 → 116**。
- **证据（8 个内联进 `setup_level`）**：`setup_level` 本体 `0x499740`（FDE `0x499740..0x49e56a` = **20010 B**），体内恰有 **8 条 `call 0x466d20`**，各臂区间 `0x499957`/`0x499e1e`/`0x49a3f2`/`0x49a924`/`0x49af3c`/`0x49b472`/`0x49bb63`/`0x49bf41`，配 8 组 `Location` ⇒ 三条正向证据（不再靠"没有独立锚"倒推）；`0x49c688`→`0x49f510`（关 4）… `0x49ca64`→`0x4ab500`（关 19）；另 `0x499860`/`0x4a43a0`/`0x499952`/`0x4ac440` 等落点。`get_module` 的 8 个单态按 `docs/02` §22.3 定名：`0x46a490` Player / `0x46a770` Soldier / `0x46abc0` Mode / `0x46ad30` PlanePos / `0x46b740` Turn / `0x46b8b0` Team / `0x46be70` GameState / `0x46c150` Target；**只有第 11/14/15 关**调 `0x462d20`（`set_turn_mode`）；`cmpq/movq/incq $…,0x10(%r14)` 三连（`0xffffffffffffffff` 为 `borrow_mut` 魔数档）；`0xd9`（217 B）那 3 个关只 `reset_mask`（`0x3f19a0`）、`0x191`（401 B）那 3 个关；54 个 setup 里 16 个调 `0x467530`（`path_calculator`）、3 个"无障碍关"（554 B）只调 `0x3c62b0`；`0x466d20` 有个上限 5 的循环（`cmp dword [rsp+0x44],5` @ `0x466e10`）；第 3 关第二闭包 `0x49f360` 是 16 B 的 `mov al,1; ret`（恒定 `true` 桩、**没有 Location 锚**）。 · 其余指针：`fixtures/level_setup_anchors.tsv` `tools/addr_probe.py` `tools/loc_xrefs.py` `fixtures/name_to_addr_v2.tsv` `tools/function_coverage.py` `tools/coverage_matrix.py` `tools/check_doc_refs.py` `tools/boundary_audit.py` `0x518377` `0x46b180` `0x45a340` `0x516370` `0x51644b` `0x5163c7` `0x4592d0` `0x518240` `0x518318` `0x46aa50` `0x518297` `0x519840`
- **档位**：22 个函数边界与 8 条 `call 0x466d20` = `观测`（指令 + `Location` 双向）；13 个独立函数的语义 = `观测`；**26 条闭包行 = 工具口径命中，不算复原**；闭包本体 = `未知`。
- **遗留**：① `GraphwarLevelManager` 的**字段集仍然未知**（无任何偏移/尺寸/`Location` 证据）⇒ **不建模字段**；② **20 个"第二闭包"的语义未知**（判什么、返回 false 后调用方是重抽随机数还是换实体）；③ 我自己引入又修掉一个坑：第一版把 `0x466c40`（`GraphwarLevelGenerator::generate_terrain`）当成了 setup 的一部分。余力项按性价比：`graphwar_game_client`（24 条，`connect 0x518320`（`..0x5183fb`，219 B…
- **否证（规格前后半句一对错）**：「21 个 `setup_level_N`」**对**，「+21 个闭包」**不对** —— 闭包是 **27** 个（15 关各 1 个第二闭包 ＋ 6 关各 **2** 个）；且第 3 关第二闭包 `0x49f360`（16 B 的 `mov al,1; ret`，恒定 `true` 桩）**没有 `Location` 锚**。

## 99. 客户端**最后 7 份 12 行存根**全部装成原版 `.tscn` —— `client/scenes/screens/` 16 份**逐字节全等**、**0 份存根**、手抄节点树净删 **391 行**；`FN_SHOW_VICTORY 0x3da130` 那条死链接上节点层

- **结论**：**7 / 7 装上**（每份 `cmp` 与 `recovered-src/` **逐字节相同**）；`client/scenes/screens/` 里 12 行存根剩 **0 个** —— 16 份全部与原版逐字节相同，合计 **3 933 行 / 601 个 `[node]`**（注意 `game_setup.tscn` 对应的原版文件名是 **`GameSetup.tscn`**，只是大小写）。手抄节点树**净 −391 行**（`git diff --numstat`：删 **728** / 增 **337**，增的是"接线说明 + 节点句柄 + FN 接线"）。
- **证据（一份的代表：`main_menu`）**：`main_menu.tscn` 138 行 / 25 节点 / **4** 原生按钮（存根只有 12 行）→ `main_menu.gd` 168 → **79**（−108 / +19，净 −89），删掉 `build()` 整棵 25 节点手抄树 ＋ `_menu_button`/`_v_spacer`/`_h_spacer`。 · 其余指针：`0x3da130` `0x3d9000` `tools/frame_capture.py` `tools/frame_diff.py` `0x4f57d0` `0x4f8850` `0x4f8990`
- **遗留**：① `main_menu` 的 `VersionLabel` 文本仍是**我方推断**（读 `ProjectSettings`，`.tscn` 里静态是 `"0.0.0"`）；② `player_screen` 的手抄树比台账估的多 —— 台账按 `build()` 区间记 `38 行 / 4 次造节点调用`，实际静态骨架摊在 `build()` + `_shop_page` + `_build_right_column` + `_build_skin_block` + `_build_pending_block` **五个函数**里（净删 **118** 行）⇒ **台账…
- **否证（反事实测出来的）**：「八屏 0 px」这个基线**本机复现不出来** —— 把本轮 `client/` 改动 `git stash push -u -- client/` 后 `--import` 重采，`campaign` **3 827 px** / `level_popup` **2 244** / `join_level_popup` **2 244** / `replay_play` **60 637 px** ⇒ 0 px 是**采样运气**，不是稳定读数。

## 100. `client/tools/*_check.gd` 那 **1961 条 headless 断言**的**期望值来源**第一次被审 —— `M`-镜像 **27 → 3**（3 条保留且注明）、断言 **1961 → 1978**、三条反面对照全部变红

- **结论**：判据只有一句 —— **「把实现改错，它会不会红」**。据此在 14 个 `*_check.gd` 脚本里查出 **27 条 `M`-镜像**（镜像我方实现、改了实现也跟着改 ⇒ 恒真），改掉 **24 条**、留 **3 条**（逐条注明为什么留）⇒ 断言总数 **1961 → 1978**。三条**反面对照**（临时把被测实现改坏）**全部变红**，三次都复原且 `git diff src/` 为空。
- **证据（改掉的典型，每条都钉到原版指令）**：A01 `entity_drawer_check` 的 `kids[0].scale ≈ want["scale"]` ← `0x4b9745`/`0x4b9749`（`src/entity_drawer.rs::sprite_transform`）；A02 `kids[0].position ≈ want["position"]` ← `0x4b9530`（position 分量，字面量向量）；A10 `curve_on_screen_check` 的 `_expected_revealed(12.0,10,100) == 60` ← `0x4b67a0`（`min(len, true_len)` 口径）；A11 `_expected_active(73,10,100)` ← `0x3be5f6`（`active_tick < tick && 30…`）；B01 `plane_on_screen_check` 的 `last_transform.x/y/s ≈ plane_size*0.5 / derived_s` ← 常量 `0x1b9fc8`（= f32 50.0）与 `fixtures/board_geometry_equiv.tsv` 的实测矩形。 · 其余指针：`tools/headless_audit.py` `fixtures/headless_assertion_audit.tsv` `tools/check_doc_refs.py` `fixtures/guardrails.json`
- **档位**：静态判据 —— 改掉的那些 = `观测`（指到原版地址/常量）；**3 条保留项**与"恒真"的残余 = `推断`。

## 101. 回放屏「回归」裁决：**0.1858 % 是真的、不是空画面**；master 的 2.710 % 是**真回归**，窗口已收窄到 `(a3ed8c7, 5f74a29]`，差异 = **右三键列整体下移 48 px**

- **结论**：**0.1858 % 那次不是空画面** —— 在 `57f5266`（T21 记录点）上用**同一套带 seed 的配方**跑出 `replay_end` **4 138 px / 0.1858 %**、`replay_play` **4 408 px / 0.1979 %**（与 §71 的表同值），两侧 `replay_play_1` 亮像素 **52.5 %**（空画面是 0.0 %）。**2.710 % 是真回归**：同配方下 `a3ed8c7`(T29) **1 714 px / 0.077 %** → `5f74a29`(HEAD) **60 367 px / 2.710 %**…
- **档位**：全节结论 `观测`（真机真帧 + 逐像素 + 逐块）；48 的成因 `推断`；一处口径提醒 —— lead 记的 `replay_end` **2.723 %** 与本轮 `5f74a29` 的 **2.7104 %** 是**两次独立采集**（差 0.013…
- **否证**：①「0.186 % 是空画面造成的」**被证伪**（亮像素 52.5 %）；② `d4fdf32`(T46) 这个 bisect 点**作废** —— 我方侧黑画面（亮像素 0.0 %）是**陈旧 `.so`** 导致 `play_screen.gd` 解析失败，不是真实读数。
- **遗留（没修）**：lead 收尾令停手；本轮把病灶**收窄到一个容器 + 一个常量级偏移**并给出下一步判据 —— 去 `0x3c6f40`（`GraphwarReplayScreenControl::process`）附近找"回放版式"那段的字段写入。
- **证据**：`fixtures/replay_regression_bisect.tsv` `tools/selftest.gd` `tools/frame_capture.py` `tools/frame_diff.py`

## 102. `client_connection_handler` 的 **7 条 F3 全部落成真函数**（该模块 F3 缺口 **7 → 0**），函数级复原率 194/527 → **202/527（38.3 %）**；顺带**证伪了本模块文档两条旧结论**

- **结论**：8 行模块的 F3 缺口 **7 → 0**（全部落成带函数体的真函数），函数级复原率 **194/527 → 202/527（38.3 %）**。同时**证伪**本模块 `FUNCTIONS` 表的两条既有结论并就地更正。
- **证据（7 条落码函数的 FDE 边界与体内锚点）**：`0x438880..0x438ca2`（`0x422`，`connect::{{closure}}` 连接线程本体；`0x4388a0`/`0x9bafd0`/`0x8f40a0`/`0x4388ee`/`0x438a0e`）· `0x4592d0..0x459685`（`0x3b5`，`disconnect`；`0x4592eb`/`0x4593ed`/`0x45944c`）· `0x459690..0x459834`（`0x1a4`，`forward_event`；`0x4596ec`/`0x459705`/`0x459735`/`0x3e2830`）· `0x459840..0x459944`（`0x104`，`get_connection_state`；`0x45987e`）· `0x459950..0x459986`（`0x36`，`handle_connected_to_server`；`0x45995a`/`0x459962`/`0x459968`/`0x45995f mov eax,dword [rsi+8]`，判别值 `0x8000000000000007`）· `0x459f20..0x45a335`（`0x415`，`tick`；`0x459f46`/`0x45a030`/`0x45a065`/`0x45a0dc`/取队列 `0x3d86a0`）· `0x45a340..0x45a55d`（`0x21d`，`connect`；`0x45a39b`/`0x45a3bf`/`0x45a41e`/`0x439e80`）；`0x45a49f lea r8,slot 0x956d90` 落在 `0x45a350 lock [r15+0x10]` ⇒ `self+0x48` = `Arc<Mutex<ConnectionState>>`；`0x45a488` 是 `lock()` 的 **poison 分支**（msg `called Result::unwrap() on an Err value`，`0x2b` = 43 字节）；`0x45a4ed` 引用的 `0x956b98` → `library/std/src/thread/functions.rs:131:29`，**不占本文件 Location**… · 其余指针：`tools/addr_probe.py` `fixtures/client_handler_anchors.tsv` `fixtures/function_coverage.tsv` `fixtures/name_to_addr.tsv` `tools/function_coverage.py` `tools/coverage_matrix.py` `tools/check_doc_refs.py` `tools/boundary_audit.py` `0x45a257` `0x45a288` `0x956cd0` `0x447470` `0x45a156` `0x4780c0` `0x43b101` `0x43b070` `0x8f40a0` `0x45a3df` `0x45a3f6` `0x459990` `0x4599b0` `0x4599d0` `0x3d3250` `0x3d1670` `0x459f20` `0x459690` `0x459950` `0x4c4c20` `0x4bd030` `0x4bd280` `0x4bce80` `0x4d88b0`
- **档位**：7 条边界 `观测`（`fde → dis → callers → locs` 四路互证）；**3 个函数边界是 `推断`**（写清缺什么：键序与空白**没有抓包样本**那一层…
- **否证①（最重要）**：**`0x438880` 不是订阅闭包 #1，而是 `connect` 的连接线程本体**（原表挂在 `subscribe_to_events_event_handler::{{closure}}#1` 上、标 `Link::NoAnchor`，同行注释自承"没逐条对上它到底是哪一个闭包"）。四条**互相独立**的证据：① 它引用的 4 条 `panic::Location` 是 `135:61`（`set_nonblocking` 的 `expect`）/`136:40`/`137:46`/`140:46`…
- **遗留（本轮没动，逐条点名）**：`0x4599f0 new` 仍是 **F2**（234 条指令，超范围）；`game_client` 的 `connect 0x518320` / `disconnect 0x516370`（它们就是 `0x45a340` / `0x4592d0` 的唯一调用者，本条落完后**已有被调者**）；`setup_control` 的 9 条 F3（`0x4c1e40 update_name`、`0x4c2140 update_rank`、`0x4c2b90 is_leader_local`、`0x4c2ef0 update_soldiers`、…

## 103. 回放屏 48 px **定案并修掉**：多出来的 96 px 全在 `RightControls/HBoxContainer`（Fire 行）这一层的 `custom_minimum_size.y`；原版藏的是 `FireContainer` 一个节点（`0x3d9b50`）⇒ 行高 0

- **结论**：48 px 由 **`RightControls/HBoxContainer`（Fire 那一行）自己**贡献 —— 它的 `combined_minimum_size.y` 是 **96**，而**天然最小高是 0**（`FireContainer` 的两颗子按钮被藏 ⇒ `min=(0,0)`）⇒ 这 96 **只可能来自我方那句 `custom_minimum_size = (0, 96)`**。**为什么平移是 48 而不是 96**：列高 `H=1058` 两侧相同、grid 高 396 两侧相同 ⇒ 96 的余量被**两个** `size_flags_vertical=3` 的间隔**均分**…
- **档位**：全节 `观测`（真窗口 `@@LAYOUT` dump + 指令 + 真帧逐项 0 px）；**地址口径 = ELF vaddr**（Ghidra 地址要 `+0x100000`）。
- **否证**：§101.3-C 的三个候选里**①成立、②③不成立** —— 病根就是那一行 `custom_minimum_size`，**不是**间隔被别的写点改过。
- **遗留**：`src/graphwar_play_screen_control.rs` 里那两处 `推断`（第 3 个节点是 `FireContainer`、成员名未知）**本轮没改那个文件**，但证据已摆进本节 ⇒ 可升 `观测` 并把 `0x8ab200` 的 class/method 串写进注释。**没改**：`tests/**`、`client/tools/*_check.gd`（headless 条数 1978 不变）、门槛/护栏文件、`docs/00-status.md` / `HANDOVER.md` / `README.md` / `coverage-matrix.*`…
- **证据**：`0x3d9b50` `0x3d9e40` `0x3d9ce6` `0x3d9b94` `0x1bf8c7` `0x3d9be2` `0x3d9be4` `0x3d9c64` `0x3d9c66` `0x3d9ce8` `0x3d9d65` `0x3d9d6a` `0x3d9de3` `0x9ba978` `0x8ab200` `0x8ab253` `0x29ef2d` `0x8ab268` `0x29ef4c` `0x8ab27d` `0x9a2976c2` `fixtures/replay_layout_dump.tsv` `tools/addr_probe.py` `tools/frame_capture.py` `tools/frame_diff.py` `tools/coverage_matrix.py` `tools/check_doc_refs.py`

## 104. `_scaffold` 第二批语义搬家 —— **11 个 `*_class.rs` 的 gdext 方法体按 `panic::Location` 搬回原版模块**，`_scaffold` 生产函数 **1152 → 750（−402）**；反汇编复核 3 处、我方语义写错 **0 条**，但挖出 4 条**证据口径/结构**问题

- **结论**：11 个 `*_class.rs`（**402 个生产函数**）整份搬回同名模块，`_scaffold` 生产函数 **1152 → 750**。「装着原版模块方法体」的 `*_class.rs` 只剩 **2 个**（`graphwar_setup_control_class.rs` 50 = 禁区、`graphwar_ad_switch_class.rs` 7 = 基类没定）；另 3 个（`replay_driver_class` 51 / `replay_meta_class` 14 / `axis_drawer_class` 24）判明**留原地是对的**（前两个是我方自造的回放驱动/元数据，第三个是手写 C ABI）。
- **证据（11 处落点 → 新模块）**：`entity_drawer_class.rs`(97)→`src/entity_drawer.rs`（`draw `0x4b2890`` / `ready `0x4b4130`` / `process `0x4b4b60`` / `update_sprite `0x4b9530``）· `graphwar_plane_class.rs`(50)→`src/graphwar_plane.rs`（`init `0x4b7380`` / `ready `0x4b7a70`` / `process `0x4b83f0``）· `graphwar_root_node_class.rs`(48)→`src/graphwar_root_node.rs`（`process `0x3a5760``（2028 B）/ `0x3a2e10`）· `graphwar_button_class.rs`(34)→`src/graphwar_button.rs`（`ready `0x4e3f20..0x4e429d``）· `graphwar_function_input_class.rs`(32)→`src/graphwar_function_input.rs`（`0x4fd1b0`/`0x4f3210`/`0x4f3910`/`0x4f44c0`）· `player_showcase_class.rs`(31)→`src/player_showcase.rs`（`0x4e6480`/`0x4e68f0`/`0x4e5400`）· `obstacle_drawer_class.rs`(26)→`src/obstacle_drawer.rs`（`update `0x3ee190``）· `effect_drawer_class.rs`(25)→`src/effect_drawer.rs`（`draw `0x4e1520``）· `graphwar_lan_vbox_class.rs`(23)→`src/graphwar_lan_vbox.rs`（`process `0x4f90b0``）· `long_press_animation_class.rs`(18)→`src/graphwar_long_press_animation.rs`（`draw `0… · 其余指针：`0x4e410d` `0x4e3f4e` `0x4e3fc7` `0x4e3f20` `0x4e4040` `0x4e42a0` `tools/plane_on_screen.*` `tools/check_doc_refs.py` `tools/audit_client.py` `fixtures/scaffold_migration2_plan.tsv` `fixtures/name_to_addr_v2.tsv` `tools/addr_probe.py` `tools/coverage_matrix.py` `tools/boundary_audit.py` `0x498c70` `0x4d8100` `0x4d83fb` `0x19eff8` `0x41cdcd6500000000` `0x19fdc8` `0x400921fb54442d18` `0x401921fb54442d18` `0x3b9aca00` `0x4b4130` `0x4b419b` `0x1c2a8e` `0x4b41a7` `0x4b41af` `0x9bb030` `0x514b40` `0x4b7a70` `0x4b7af8` `0x4b7cb1` `0x1c2b32` `0x1c4258` `0x1c425f` `0x1c4268`
- **档位**：搬迁与三处复核 = `观测`；无 `Location` 锚的 3 条只能到 `推断`。
- **遗留**：① 两个禁区/未定文件；② 原版 `process` 的 4 次 `HashMap::retain` 清理判据**仍未知**（`entity_drawer::UNKNOWNS` 第 2 条）。

## 105. 控制器迁回 Rust **第二批** —— audio / expr / frame / color 四段；挖出**改前就与真值不符的 9 处**（`expr.gd` 那台求值器在 4 条语义上是错的、`gw_audio.gd` 的资源槽表 5 条全错）

- **结论**：四段迁完，`.gd` 行数 `client/src/audio/gw_audio.gd`、`client/src/core/expr.gd`（**229 → 65**，−164）、`client/src/net/frame.gd`、`client/src/screens/play_screen.gd`（`assign_colors`）的规则层收进 `src/graphwar_audio_control.rs` / `src/math_function.rs`（`lex` :76 = 解析器 `0x4ed670` / `eval` :52 = 求值器 `0x4eb9d0`）/ `src/graphwar_stream_buffer.rs` /…
- **证据（9 处里的 6 处硬错，全部指到指令）**：① `gw_audio.gd` 的 `SOUNDS[].slot` **5 条全错**（`explosion→0xa0`、`squash→0x80`、`spark→0x90`、`pop→0xa0`、`unpop→…`；原版在 `0x4bf550`）；② 由 ① 推出的音量后果也错：`pop` 应 **0 dB**、`unpop` 应 **−5 dB**，我方都按 −15 dB（逐位：`0x4bf39e` ＋ 常量槽 `0x1b9ba0`）；③ `expr.gd` `_apply_func`：`sqrt(-1)` 我方给**正 NaN**（显式 `if a>=0`），而 `sqrtsd`（`0x4ebb26`）给**负 NaN**；④ `expr.gd` `_apply_op` 除零：我方一律返回正 NaN，而 `divsd`（`0x4ebb4e`）是 `1/0=+inf`、`1/-0=-inf`、`0/0=负 NaN`；⑤ `frame.gd` `decode_buffer` **没有读侧上限**（只挡了写侧 `0xffff`），原版读侧单帧上限 **`0x1000` = 4096**，超了报 `Messa…`（`0x45c590`、`0x3d8713`）；⑥ `play_screen.gd` `assign_colors`（`0x464d10`）三处缺兜底：6 色全被占时**没有兜底**、`used` 判重跨队共享（这点对）但**没有 `%180` 兜底**；`frame.gd` 的字节序假设（仓库里只有**解析后文本**、无原始帧字节 ⇒ 只能 `推断`）；`humm` 的音量仍**没有观测**（`graphwar_audio_control` 模块文档 §6）⇒ 显式记成 `HUMM_VOLUME_DB = -5.0` 并标 **推断**。 · 其余指针：`tools/frame_capture.py` `fixtures/controller_migration2_ledger.tsv` `tools/coverage_matrix.py` `tools/check_doc_refs.py` `fixtures/frame_diff_thresholds.txt` `tools/merge_check.py`
- **档位**：①②③④⑤ 都是 `逐位`（指令 + 常量槽）；`humm` 音量与 `frame.gd` 字节序 = `推断`（缺什么已写明）。
- **遗留**：另有 3 处属"改前就与真值不符"但只登记（见台账）；`examples/serve_match` 与 `client/libgw2_rebuild.so` 的三件套顺序不可省。

## 106. 第二批 S-self 换真值 —— `play_screen_control` / `game.rs` / `broker` / `level_generator` / `function_evolutionator` / `diffconv` 共 **50 条换成外部真值**，`真 bug 报告 0 条`；挖到的 6 条是**协议/模型口径**而非实现错误

- **结论**：按 §96 留下的方法论「**按「被测对象有没有二进制对应物」排**」挑 **78 条**（`play_screen_control` 20 / `game.rs` 14 / `broker` 8 / `level_generator` 11 / `function_evolutionator` 15 / `diffconv` 10），**50 条换成外部真值**，**28 条如实登记为"换不了 / 部分"**（不硬凑）。**真 bug 0 条** —— 新真值下旧实现**一条都没变红**。
- **证据（三类真值来源，预注册在 `fixtures/test_expectation_plan2.tsv`）**：① **冻结语料**（403 份快照，**先核 `fixtures/guardrails.json` 的 corpus sha256**）29 条 —— `EndOfTurnInfo`/`FunctionActive`/`EffectInfo`/`FunctionPoints`/`TurnCountInfo` 的真实取值（`L/*` `G/*` `D/*`）；② **unicorn 直调真二进制** 15 条 —— `random_function 0x4ef020` / `mutate 0x4ee720` / `assemble 0x4ee0e0`，注入 ChaCha key 后逐 token 读 `Vec<Token>`（例：`mutate([VarY]) → [(Add),(Const 0x403b458e13264d43),(VarY)]`）；③ **真实抓包** 6 条 —— `fixtures/protocol_match.jsonl`（86 帧）＋ `fixtures/levelgen_draws.txt`/`fixtures/levelgen_obstacles.txt`（`B/*` `V/*`）。真值表 `fixtures/test_expectation_truth2.tsv`（148 行），生成器 `tools/gen_test_expectations2.py`。 · 其余指针：`tools/ai_gen_parity.py` `tools/gen_test_expectations2.py` `tools/check_doc_refs.py`
- **档位**：50 条里 ①②③ 各按来源分档（冻结语料与 unicorn = `逐位`；抓包 = `观测`）；**28 条登记项 = `推断`/`未知`**（逐条写清缺什么）。
- **遗留**：`tests/half_step.rs` 余 3 条、`plane.rs` 余 0 条、`graphwar_team_manager.rs` 4 条 —— 都属"收集/统计类，需要新造测量"；下一批挑"没有二进制对应物"的那批（不要在这批剩下的自洽层打转）。
- **否证**：第一版 `L03` 断言**写错了** —— 曾以为「真采样器 `end_x` 必须等于回放的 `end_x`」，实测**不等**：真批 `end_x` 是被障碍/靶子**挡住那一刻**的 x（碰撞点），纯采样器会一直走到画布边 ⇒ 改成「按碰撞点截断点数 ＋ ±1 tick 区间」，并把已冲出画布那发**排除**并写明原因。

## 107. 审计面④补审：`docs/guide/` 的「档位声明 vs 物证」—— **155 条抽样：有物证 115 / 档位与物证不匹配 21 / 无物证 11 / 与源码冲突 7 / 与回放冲突 1**；手册自己的统计全对，但 **AI 适应度的敌我项是反的**、`docs/21` 台账 6 处过期

- **结论**：155 条抽样里 **有物证 115 / 档位与物证不匹配 21 / 无物证 11 / 与源码冲突 7 / 与回放冲突 1**。手册自己的统计（32 个档位计数 + 8 个行数）**全对**；错的是 **8 条真错**与 21 条档位不匹配，**其中 5 处正文 + 2 处台账把 AI 适应度的敌我项写反了**。
- **证据（最重的一条：AI 适应度敌我项反了）**：`guide/04-AI与难度.md:117`（另 `:256`）＋ `guide/01:224` ＋ `guide/05:188-189` ＋ `docs/21-guide-manual.md:241,410` 都说「`hits` = 弹道命中的士兵数，**不分敌我**；友军惩罚项**恒为 0、是死代码**」并标 `[逐位]` —— **三重否证**：① 指令两支 `0x51ae21`–`0x51ae5a`（异队 +1 / 同队 −1，见 §78 的适应度项与 `src/_scaffold/ai_explain.rs`）；② `docs/147-ai-behaviour.md` §3.3；③ `docs/archive/AI.md` **文首横幅自己写着该结论已被证伪**（手册引用了 §4 却漏了那行横幅）。⇒ 手册**自己的 bot 篇是对的**，正文反向。 · 其余指针：`0x19fc78` `0x19f8c0` `0x19fbc8` `0x19fd40` `0x19f098` `0x3f847ae147ae147b` `0x19bb8d` `0x19332c` `0x3e3d75` `fixtures/protocol_field_recount.tsv` `fixtures/source_audit_guide.tsv` `tools/replay_attrib`
- **档位不匹配（21 条）分三类**：把"我方单测/等价性测试"标 `逐位`（`[逐位]` 只认与真二进制对拍）；把"推断"写成陈述句；把旧读数当现值。**无物证（11 条）**共同点 = 结论大概率对（与 `src`/`docs` 自洽）…

## 108. `setup_control` 的 **9 条 F3 全部落成真函数**（F3 缺口 **11/21 → 2/21**）＋ `game_client` 的 `connect`/`disconnect` 2 条；函数级复原率 202/527 → **214/527（40.6 %）**；**证伪**本模块一条旧结论

- **结论**：11 条一次落码，`graphwar_setup_control.rs` **F1 0→10 / F3 11→2**、`graphwar_game_client.rs` **F1 4→6 / F3 24→19**，全仓 **202 → 214（40.6 %）**。⚠️ 那两个 **F2 +3 不是进展**，是审计工具的 **hyb 误配**。
- **证据**：11 条 FDE 边界（`0x4c1e40`/`0x4c2140`/`0x4c2b90`/`0x4c2ef0`/`0x4c4c20`/`0x4bd030`/`0x4bd280`/`0x4bce80`/`0x4d88b0`/`0x518320`/`0x516370`，逐条体量/唯一锚在 `fixtures/setup_control_anchors.tsv`）；三条**名未定**者的机理：`0x4bce80` = `Once` 惰性初始化（`lock cmpxchg [0x9c0e80]`，装 `0x4d98d0`/`0x4d9820` 两个函数指针进两张注入表）、`0x4bd280` 与已确认的 `0x4bd030` **逐项同形**、`0x4d88b0` 走 `Rc<RefCell>` → `[env+0x1f8]` → `call *[0x9bc160]`；模块名表用 `get_module` 单态核对（`0x46ba20`/`0x46bfe0`/`0x46a490`/`0x46c430`/`0x46a770`/`0x46b8b0`/`0x46a8e0`/`0x46b180`）。实测纠错：`0x4c5262 mov r8d,0x13` 是 **19** 不是 18（单测立刻红）；`fixtures/function_coverage.tsv`（该模块 21 行 F1 0→10）、`fixtures/boundary_audit.tsv`（归属）、`fixtures/name_to_addr.tsv`。 · 其余指针：`fixtures/setup_control_anchors.tsv` `fixtures/windows_name_to_addr.tsv` `fixtures/name_to_addr_v2.tsv` `tools/function_coverage.py` `tools/addr_probe.py` `tools/coverage_matrix.py` `tools/check_doc_refs.py` `tools/boundary_audit.py` `0x3b0830` `0x4d3180` `0x4c27f0` `0x4c2b90` `0x4c2ef0`
- **档位**：11 条边界 `观测`（FDE ＋ 体量 ＋ 唯一锚）；三条名未定者 **体 `观测` / 名 `未知`**。
- **否证（本模块旧结论）**：**`0x4c2b90` 不是"模式面板同步"**，它**返回 `bool`**：`0x4c2db9 mov bl,1`（命中）/ `0x4c2e03 xor ebx,ebx` / `0x4c2e15 mov eax,ebx` —— 真语义 = 遍历 `GraphwarPlayerManager` 玩家表，每条经 `0x3bf230` 取 `i32`（`0x4c2d5c`）到 `0x4c2d66 shl rdx,2` 的表里线性比对（`0x4c2d75`），**命中即 true**…
- **遗留**：`game_client` 还剩 **19 条 F3**（大半是"取 `+0x40` 句柄 → 调内层一次"同一模板）；`0x3bf230`/`0x41ce80`/`0x405d20`/`0x3ec130` 语义未解；引擎接缝只能用 trait `SetupEngine` 接出（`0x3ac770`/`0x3acb00`/`0x3ab590`/`0x3ad570`/`0x3adc50` 等 5 类）。

## 109. 数据结构审计（第二轮）：**19 个结构体/类型逐项对表 —— 7 `match` / 0 `mismatch` / 12 `unknown`**；`EventInfo` 从 3 字段**收回 2 字段**、`GameInfo` 的 5 个枚举字段真类型**全部对上**

- **结论**：19 行（2 个负载/记录结构体 ＋ 5 个枚举 ＋ 12 个非 serde 结构体）逐项对表得 **7 `match` / 0 `mismatch` / 12 `unknown`**。两处定案改了源码：`EventInfo` 由 T32 记的 3 字段**收回 2 字段**（**T32 记「我方没有这个结构体」是错的**）、`GameInfo` 的 5 个枚举字段真类型**全部对上**（我方原来把这 5 个都当 `String`）…
- **证据（`EventInfo` = `{ event, tick }` 两字段，`event` 在前）**：`.data.rel.ro` 槽 `0x950560` → addend `0x1bcba0`，`read(len=40)` = `struct EventInfo with 2 elements`；字段名 `event@0x1bc845`（len 5）/ `tick@0x1b925c`（len 4），来自 visitor `0x396de0` 的 missing/dup 臂；**顺序** = `visit_map` 末尾按声明序构造 → `missing_field("event")` 在 `0x397592`、`missing_field("tick")` 在 `0x397843`；**布局** = `event@0x00`（`GraphwarEvent` 0x48 B）/ `tick@0x48` / 元素步长 `0x50`（`Vec` 扩容闭包 `0x3d4fa0`）；**`tick` 宽度** = `save_game`（`0x3d5740`）在 `0x3d62ac` 用 `mov ecx, dword ptr [rax + rsi + 0x48]` 读 ⇒ **4 字节**；`game_state` 单态 `0x3cc260` = `enum GameState`（我方 `String` ❌）· `address` `0x3cbab0` = **32 字节、1 字节 tag、2 变体**的枚举、线上是串（我方 `String` 24 B ❌）· `axis_mode` `0x3cb560` = `enum AxisMode` ❌ · `function_mode` `0x3cb670` = `enum FunctionMode` ❌ · `turn_mode` `0x3cbf70` = `enum TurnMode` ❌ · `time_mode` `0x3cbce0` = `enum TimeMode` ❌ · `locked` `0x3cbb80` = `bool` ✅… · 其余指针：`0x5f5e0ff` `tools/struct_audit.py` `fixtures/struct_audit_plan2.txt` `tools/coverage_matrix.py` `tools/check_doc_refs.py` `tools/boundary_audit.py` `tools/bit_exact_attrib.py` `0x506124` `0x506128` `0x3cb250` `0x3cc060` `0x46f020` `0x1c17c0` `0x3cb560` `0x1be124` `0x518a10` `0x1c6350` `0x19f768` `0x3cbdb0` `0x457790`
- **档位**：形状（字段数/顺序/宽度/偏移）= `观测`；**类型身份**凡拿不到符号的一律 `推断`，按纪律**不改类型只登记**——典型是 `address` 那个 32 字节枚类型（`0x3cbab0` 的尾调用 `0x3e73a0` 首指令…
- **遗留**：`E7` 窗口明示原版某结构体有 **4 个字段、我方少 2 个**（`Vec<EventInfo>@0x18` 与 `Weak<RefCell<ModuleContainer>>@0x40`；窗口偏移 `0x08/0x18/0x40/0x48`、下界 `0x49`），但按判据只能记 `unknown`；12 条 `unknown` 逐条写清缺什么（`fixtures/struct_audit2.tsv`）。

## 110. 连官服抓包：**8 类「403 份冻结回放里零真实帧」的协议事件，6 类拿到真帧、1 类证伪、3 类仍抓不到**

- **结论**：403 份冻结回放里**零真实帧**的 8 类协议事件中，**6 类拿到真帧**（送进 `fixtures/protocol_live_frames.jsonl`），**1 类被证伪**（它根本不是事件），**3 类仍抓不到**（缺触发条件，**不许用推断填**）。与 `WIRE_SPEC` 逐项差异 **0 处**。9 条自洽断言的期望值**换了 6 条**（3 条仍换不了，注释里写明缺什么）。
- **证据**：三张表 `fixtures/protocol_live_frames.jsonl`（真帧）/ `fixtures/protocol_zero_frame_events.tsv`（零帧清单）/ `fixtures/protocol_enum_domains.tsv`（枚举域名）/ `fixtures/protocol_live_expected.tsv`（单测真值）；抓取脚本 `tools/live_capture/live_wire.js`（frida hook libc socket）、`tools/live_capture/diag_syscalls.js`（诊断）、`tools/live_capture/parse_live.py`（解析）、`tools/frida_gate5_wire.js`、驱动 `tools/gw2_step_drive.py`；采集方案 `docs/plan-official-capture.md`。 · 其余指针：`tools/coverage_matrix.py` `tools/check_doc_refs.py` `tools/boundary_audit.py`
- **档位**：6 类真帧 = `观测`（抓包字节）；与 `WIRE_SPEC` 零差异 = `逐位`（字段序/宽度）；3 类未抓到的语义 = `推断`；"缺什么触发条件"= `未知`（逐条写明）。
- **否证 / 口径修正（我判断错的前提，照实记）**：① **聊天输入焦点** —— 原以为点开聊天按钮就有输入焦点，实测**弹窗是全屏透明覆盖层**，必须先点 `ChatBox` 才把焦点交给 `ChatLineEdit`（判据 `recovered-src/ChatBox.gd::_gui_input`）；② **`EndingGame` 不是事件** —— 曾当 `{"EndingGame":…}` 帧找，白跑一轮才发现它是别的东西；③ 去重合并逻辑（写方向抓不到、读方向两端各读自己方向）**实测数 = 0，没起作用**，留着当保险。

## 111. `docs/guide/` 的 `[逐位]` 逐条收紧：**293 条正文标记 → 真逐位 22 / 降观测 209 / 降推断 50**，回改 **259 处**

- **结论**：293 条正文 `[逐位]` 标记逐条重判后，**真逐位只剩 22 条**、**209 条降 `[观测]`**、**50 条降 `[推断]`**、判不了 **0 条**，共**回改 259 处**。判据全文在 `tools/guide_marker_triage.py` 文件头，一句话：**有"能从真二进制读出字节/数值并与所写值比"的结果 ⇒ `T`；只有地址/指令结构/样本统计 ⇒ `O`；连可复核指针都没有 ⇒ `I`**。
- **证据（正/负对照先证明判法既能判对也能判错）**：`python3 tools/guide_marker_triage.py --self-test` —— **6 条正对照（3 T ＋ 3 O）＋ 5 条负对照，全 PASS**。逐条例：`0x46f310`「里发 `TeamInfo{Team2}`」= `O`（只有地址）；`0x51ae51 dec` 友军 / `0x51ae62 inc` 敌人 = `O`（指令助记符）；`0xfe502a`（一 tick = 16 666 666 ns，编码即该值）= `T`；读侧上限 4096 编码 `1<<12` = `T`。 · 其余指针：`0x3f847ae147ae147b` `0x1bf7d2` `0x1bfe12` `0x417560` `0x19fc78` `0x19f8c0` `0x4f11e0` `0x4f15b0` `fixtures/eval.tsv` `tools/guide_marker_triage.py` `fixtures/guide_marker_triage.tsv` `tools/check_doc_refs.py`
- **档位**：本节的判法结论 = `观测`（判据可复算 ＋ 正负对照）；被降档的条目按新档位（`观测`/`推断`）记录；`R4` 那 7 处混合条**仍是最弱的一档**。

## 112. 审计面④第二轮：`docs/07`–`docs/20` ＋ `docs/archive/**` 的「档位声明 vs 物证」—— **141 条抽样：有物证 89 / 档位与物证不匹配 29 / 与源码或事实冲突 12 / 无物证 11**

- **结论**：141 条抽样里 **有物证 89 / 档位不匹配 29 / 与源码或事实冲突 12 / 无物证 11**。最值钱的不是"读起来可疑"，而是**能被冻结语料/二进制证伪的数字** —— 所以 403 份冻结回放被用来做定向核对。
- **档位**：12 条真错 = `观测`/`逐位`（每条指到指令或 `.rodata`）；29 条档位不匹配 = `观测`（文本比对）；"漏什么"= 抽样非全量 ＋ 行号会漂（`docs/16` 其余部分仍是上一轮的 22 条结论在管，本轮**没推翻也没加厚**）。
- **最危险的一条（已证伪的结论仍在被引用）**：`docs/archive/105:7` ＋ `archive/106:11` 写「**永远 x<0/x>0、773 样本 0 例外**」—— **已被证伪（2 反例）**，而 `docs/guide/01:19` **正把这两份归档当出处引用**。归档不必改结论，但**必须加"已证伪"横幅**，否则读到"永远"的人会据此写死棋盘朝向/胜负判定。
- **证据**：`0x9586d0` `0x1c18f8` `0x958740` `0x467530` `0x46f310` `0x9bbed8` `0x499ae0` `0x499ca9` `0x49a171` `0x49a19b` `0x49a744` `0x49b28e` `0x49b7ce` `0x49bdc3` `0x49bdee` `0x49be19` `0x49c29d` `0x49c2c7` `0x49f87f` `0x4a167f` `0x4a16aa` `0x4a279f` `0x4a375f` `0x4a378a` `0x4a37b5` `0x4a8bd0` `0x4a9830` `0x4a985b` `0x25b428` `0x4727c0` `0x4727c9` `0x4727cc` `0x472804` `0x47280b` `0x2b100b` `0x1c1800` `0x4659cd` `0x2fd5e0` `0x1c18c1` `0x2a4113` `0x2af0d6` `0x2a40d6` `0x465970` `0x4659f0` `0x4659db` `0x3f17bd` `0x3f17c9` `0x4b317f` `0x4d83a0` `0x9bafe8` `0x417c70` `fixtures/source_audit_docs2.tsv` `fixtures/name_to_addr_v2.tsv` `fixtures/struct_audit2.tsv` `tools/addr_probe.py` `tools/parse_replay.py`

## 113. `game_client` 的 19 条 ＋ `play_screen_control` 的 6 条 F3 —— **21 条落成独立函数**（两模块 F3 缺口 **19/36 → 0/36**、**6/10 → 4/10**），函数级复原率 **249/527 → 270/527（51.2 %）**

- **结论**：两模块 F3 缺口 **19/36 → 0/36**、**6/10 → 4/10**，函数级复原率 **249/527 → 270/527（51.2 %）**。本轮自有贡献 = 21 条；另 **34 条 F2→F1 ＋ 1 条 F3→F1（`0x4bd430`）与本任务无关**（判档口径变化，别算进展）。
- **证据（21 条的 FDE 边界）**：`get_module` `0x516450..0x5164ab` / `0x5164b0..0x51650b`；`fire_function` `0x516510..0x51696e`；`update_function` `0x516ad0..0x5172c5`；`wait_for_players` `0x516fd0`；`send_chat_message` `0x5172d0..0x51748d`；`request_lock_change` `0x517490..0x5175ac`；`request_game_name_change` `0x5175b0..0x517684`；`start_client_to_local_server` `0x515590..0x515996`、`remote` `0x5159a0..0x515b24`；事件侧 `0x4d8a00..0x4d8af4`、`0x4d8d30..0x4d8e24`、`0x4d8ff0..0x4d90e0`、`0x4d9270..0x4d9364`、`0x4d9370..0x4d9464`、`0x4d9500..0x4d95f0`、`0x4d95f0..0x4d96e0`；屏侧 `toggle_pause` `0x3d6080..0x3d619e`、`is_paused` `0x3d7630..0x3d76ef`、`enable_replay_buttons` `0x3d9b50..0x3d9e3d`、`disable_replay_buttons` `0x3d9e40..0x3da12a`、`add_player_victory_icon` `0x3db3e0`、`update_names_button_texture` `0x3dc470`、`update_view_funct…` `0x3dc630`；无名 `0x522070`（`0x480`=1152 B、5 锚，动作节 `0x1c651d`）（逐条体量/锚在 `fixtures/game_client_anchors.tsv`）；每条构造事件的函数把 tag 写成 `movabs $0x80000000000000NN` ＋ `add` 立即数… · 其余指针：`fixtures/game_client_anchors.tsv` `fixtures/function_coverage.tsv` `fixtures/function_coverage_plan.txt` `tools/function_coverage.py` `tools/addr_probe.py` `tools/boundary_audit.py` `fixtures/boundary_audit.tsv` `tools/coverage_matrix.py` `tools/check_doc_refs.py` `0x51763e` `0x5157d3` `0x5167a5` `0x516df6` `0x51750b` `0x517371` `0x3d611b` `0x3d611f` `0x9ba8f8` `0x3d6100` `0x90cdd0` `0x3d6110` `0x90c180` `0x94b340` `0x51652e` `0x9ba888` `0x517337` `0x51733c`
- **档位**：21 条函数体 = `观测`；`wait_for_players` 的 1 ms = **`推断`**（`0x51718d mov $0xf4240`，`r15 = [GOT 0x9bbcf8] = 0x906f70`）。
- **否证（任务书前提）**：任务书「`game_client` F3 = 19」与实测台账起点不一致，按实测起算（起点见 `fixtures/function_coverage.tsv` 改动前那一版）。
- **遗留**：`play_screen_control` 余 4 条**没落**（卡在缺边界，台账表尾单列"未知（未落）"）；`0x9ba978` 的**成员名未知**（只确认收一个 `bool`）；`0x515590`/`0x5159a0` 有 **5 跳身份未定**（`0x44f2b0`/`0x3d5260`/`0x469c70`/`0x5215a0`/`0x74b510`/`0x906630`）；`0x522070` 仍无名；已定的编排只有 `0x517690`/`0x518320`/`0x514d80`（**语义**只这 3 个）。

## 114. `_scaffold` 剩下 **793** 个生产函数的**逐函数归属台账**（A 707 / B 56 / C 17 / D 13）＋ 把最后 2 个「装着原版模块方法体」的 `*_class.rs` 搬完（**57 个函数 / 793 → 736**）

- **结论**：对 `_scaffold` 剩下 **793** 个生产函数建了**逐函数归属台账**（`fixtures/scaffold_triage.tsv`，预注册、先出台账再搬）：**A 707**（真属 scaffold：桥接/工具/自造）· **B 56**（装着原版模块方法体）· **C 17**（同一条规则的第二份实现）· **D 13**（判不了）。把最后 2 个 `*_class.rs` 搬完（**57 个函数**），`_scaffold` 生产函数 **793 → 736**。
- **证据（搬的 2 处 → 新落点 → 原版地址）**：① `graphwar_ad_switch_class.rs`（**7**）→ `src/graphwar_ad_switch.rs`，原版锚 `0x4e9c90` / `0x4e9ed5`（**只有 arm64 一侧的指令证据**：`are_ads_enabled` = `!owned`，arm64 `0x377cf4`）；② `graphwar_setup_control_class.rs`（**50**）→ `src/graphwar_setup_control.rs`，原版锚 `0x4c27f0`/`0x4c44b0`/`0x4c4850`/`0x4c4c20`/`0x4bcc60`/`0x4bce79`/`0x4cf670`（`tools/addr_probe.py dis 0x4cf670` 直读得到 `GraphwarSetupControl::re…`）。调用方 0 改动；3 条 `call 0x3a0fb0`（引擎 `connect` 包装）= `0x4cf8e9`/`0x4cf96f`/`0x4d09ba`；信号→回调字面量**逐对**核对 —— `text_changed`@`0x1c399b` → `on_text_change`@`0x1c2d33`、`visibility_changed`@`0x1c39a7` → `on_visibility_change`@`0x1c2d1f`、`text_submitted`@`0x1c3a0a`（`0x4d0996 mov edx,0xa`…`0x4d09b2`）→ `0x1c2d41`；节点名表 `RoomNameLineEdit`@`0x19ea20` / `Axis|Function|Turn|TimeMode…`@`0x1c2eb2`/`0x1c39b9` / `LockButton`@`0x1c39c7` / `ChatButtonSetup`@`0x1c39d1`/`0x1c39e0`/`0x1c39ee` / `ChatBox|ChatLineEdit`@`0x1c39f7`；另 `0x4d1c92`、`0x4d1c92` 段与 `0x517690`(`GraphwarGameClient::new`… · 其余指针：`tools/scaffold_triage.py` `fixtures/scaffold_triage.tsv` `tools/audit_src.py` `tools/addr_probe.py` `fixtures/name_to_addr_v2.tsv` `tools/boundary_audit.py` `tools/coverage_matrix.py` `tools/check_doc_refs.py` `tools/recovered_ad_holder_stub.gd` `0x4500c0`
- **档位**：搬迁与 2 处反汇编复核 = `观测`；`ad_switch` 的语义 = **`推断`（只有 arm64 单侧指令）**；C/D 两档 = `推断`/`未知`（逐条注明）。
- **遗留（最该搬但本轮没搬的 5 个）**：`0x3c6f40` 那侧的时钟（**缺**：先定"哪一份是原版时钟"）、`build_stub_children`（前提已被推翻，需先改结论再决定搬不搬）、`replay_meta` 头部解析 7 条、`root_wiring` 剩余桥接、`graphwar_game_client` 侧若干（与 §113 交叉）。

## 115. 第三批 S-self 换真值 —— `protocol.rs` 的 **352 帧线上真帧**、`polish_notation` 的 **16 条 reorder unicorn 真值**、`win_rule` 的 **217 份真终局**

- **结论**：三块 50 条量级的 S-self 期望值换成外部真值：`protocol.rs` **352 帧线上真帧**、`polish_notation` **16 条 reorder unicorn 真值**（`0x4f5450`）、`win_rule` **217 份真终局**。**真 bug 0 条**（新真值下旧实现一条都没变红）；但**证伪了 2 条旧文档/注释结论 ＋ 定位了 1 条「未知」**。反面对照 3 条全部按预期变红。
- **证据（口径与锚点）**：`fixtures/parse.tsv`（`protocol.rs` 真帧来源，序列化形状与线上真帧**逐字节一致** —— 这是"形状"结论，**语义仍按各自档位**：6 类有真帧 = `观测`）；`polish_notation` 的 16 条要注意 value 槽是**堆上残留**（第一版把 `0x4ed670` 解析器的输出喂 `0x4f5450` 得到过假值）；`win_rule` 侧 `0x473520` 数的是**生命表**实体，**玩家实体不算**；预注册 `fixtures/test_expectation_plan3.tsv`、真值表 `fixtures/test_expectation_truth3.tsv`、生成器 `tools/gen_test_expectations3.py`；语料指纹 `fixtures/guardrails.json`。 · 其余指针：`tools/gen_test_expectations3.py` `tools/bitexact_run.py` `tools/bit_exact_attrib.py` `tools/check_doc_refs.py`
- **档位**：形状级结论 = `逐位`（与线上真帧逐字节）；语义按来源分（真帧 = `观测`，unicorn 直调 = `逐位`）；**「双零时原版把 winner 写什么」仍是 `推断`**（`0x4759f0` 三条跳转在双零时的落点没解）。
- **否证（最重要的一条）**：T46 把 `win_rule` 判成「换不了：403 份回放里 `EndingGame` 出现 **0 次**」—— **前提被证伪**：含 `EndingGame` 的回放是 **217/401 份**，T46 那个 0 是 **gzip-grep 假阴性**（没解压就 grep）。另 `tests/win_rule.rs::mutual_wipe_has_no_winner` 的旧注释「语料里没有这种收场」也被证伪。
- **遗留**：还剩一批 S-self 未换，下一批按「被测对象有没有二进制对应物」挑（§96/§106 的方法论）；`0x3c6f40`（`GraphwarReplayScreenControl::process`）那条时钟仍只是编排层观测。

## 116. 落地 §112 的审计判决：**18 条逐条改正**（12 条真错 ＋ 6 条引文级）＋ **新发现 10 条**（文档错 7 / 上一轮审计判决本身错 3）；语料口径钉清「403 = 目录条目 / 401 = 回放」

- **结论**：18 条审计判决**逐条落地改正**（12 条真错 ＋ 6 条引文级），并**新发现 10 条**（其中 **7 条是文档错、3 条是上一轮审计的判决本身错**）。改法是「**保留原表述（划删除线）＋ 加更正块**」，`docs/archive/**` **只在原处加更正框、正文数值一个不改**。
- **证据（18 条真错/引文级的地址面）**：**1** `docs/07:230`（§3.4）`EventInfo` 字段顺序（`0x950560`/`0x3d62ac` 两处读法）· **2** `docs/10:738` ＋ `docs/15:249/438/298-305/535/537` ＋ `docs/10:1724`：`0x46f310` **不是"只有 13 个调用点"，实测 21 个 call 点**（`0x9bbed8`/`0x499ae0`/`0x499740`/`0x49e56a` 为该段边界）· **3** `docs/archive/105:7` ＋ `archive/106:11`：加"已证伪"更正框（Team1 `PosInfo`…）；**4** `docs/11:110`（§2.4 判据）`0x25b428` · **5** `docs/14:1123,1127`（§12.4 asm）：`0x4727c0 mov rax,…`/`0x4727c9`/`0x4727cc`/`0x472804`/`0x47280b`/`0x472ed7` 与常量 `0x2b100b`/`0x1c1800` 引文错 · **6** `docs/15:358,363-364`（§4.2.4 asm）：`0x46597c lea r…` 一段（`0x2af0d6`/`0x2fd5e0`/`0x2a40d6`/`0x2a4113`/`0x1c18ad`/`0x1c18c1`/`0x4659db`/`0x465970`/`0x4659b0`）位移/目标对不上 · **7** `docs/08:598`（§12.2 取锁序）：`lock cmpxchg` 序列（`0x3f17b8`/`0x3f17bc`/`0x3f17bd`/`0x3f17c1`） · **8** `docs/16:8385`：`0x4b317f movsd xmm0,[rsp+0x…` 段（`0x4b3140`/`0x4b315b`/`0x4b316d`） · **9** `docs/16:2586,4141`：`0x4d83a0 call *[0x9bafe8]` 的归属（`0x4d83a5`/`0x417c70`/`0x417c7f`/`0x417d42`）… · 其余指针：`fixtures/guardrails.json` `0x46f310` `tools/addr_probe.py` `fixtures/source_audit_docs2.tsv` `fixtures/struct_audit2.tsv` `tools/parse_replay.py` `tools/capi_check.py` `tools/gdext_probe.c` `tools/check_doc_refs.py` `fixtures/protocol_live_frames.jsonl` `0x9bbee8` `0x9bbee0` `0x46f690` `0x46f740` `0x46f76d` `0x470839` `0x470b70` `0x479af0` `0x479af4` `0x51ae21` `0x51ae51` `0x51ae62` `0x51ae69`
- **档位**：18 条改正 = `逐位`/`观测`（每条指到指令或 `.rodata`）；新发现 10 条里 7 条同档、3 条是对上一轮判决的**复核结论**（`观测`）。
- **遗留**：上一轮审计判决本身错 3 条已记录但**未回写那份台账**（属别人范围）；`docs/archive/148:46,224`（N-10）"AI 适应度无友军项"这条同源错在归档里只加了更正框，未改正文。

## 117. 审计面④第三轮：`docs/144`–`docs/162`（19 篇后期文档）—— **166 条抽样：有物证 108 / 档位不匹配 26 / 与源码或事实冲突 12 / 无物证 20**；另 **387 条「地址+指令」引文全量机核：374 干净 / 13 条引文级真错**

- **结论**：19 篇后期文档 166 条抽样 = **有物证 108 / 档位与物证不匹配 26 / 与源码或事实冲突 12 / 无物证 20**；**387 条引文全量机核 → 374 干净、13 条引文级真错**。这批是最近几轮 agent 写的，最可能把"当时的推断"当结论。
- **档位**：13 条引文错与 12 条冲突 = `观测`（机核可复算）；判定**偏严**（把"现行"二字也算档位问题），换口径真错会少 2–3 条。
- **证据**：`0x554730` `0x554750` `0x5546c0` `0x554762` `0x554770` `0x51a750` `0x3d76f0` `0x46f32a` `0x46ee00` `0x46f32d` `0x475bf3` `0x473520` `0x475bf6` `0x51a5b1` `0x51a5bb` `0x9bac80` `0x51ae51` `0x51ae62` `0x51ae4c` `0x51ae5d` `0x472948` `0x3b5870` `0x3b587c` `0x3b5404` `0x3b5408` `0x3b55c8` `0x179000` `0x3c28ac` `0x3c28b2` `0x3c28b3` `0x4b60c9` `0x4b60ce` `0x9bb000` `0x8925f0` `0x4b68de` `0x4b68e1` `0x51a162` `0x51a170` `fixtures/callgraph_fingerprint.tsv` `fixtures/source_audit_docs3.tsv` `tools/doc_cite_check_docs3.py` `fixtures/doc_cite_check_docs3.tsv` `tools/addr_probe.py` `fixtures/function_coverage.tsv` `fixtures/game_client_anchors.tsv` `tools/assemble_check.gd` `fixtures/guardrails.json`
- **否证**：`docs/151` 的「`0x554730`/`0x554750` 是函数起点」**被证伪**（所属 FDE `0x5546c0..0x554762`，起点是 `0x554770`）；`docs/archive/148:46`「AI 适应度**无**友军项」**方向反了**（`0x51ae51 dec` / `0x51ae62 inc`）；`docs/161` 的 `:149` vs `:165` **自相矛盾**。

## 118. 控制器迁回 Rust 第三批：**#3 屏表/切屏 ＋ #5 连接状态机 ＋ #6 LAN 广播流程 ＋ #10 战役关卡表** —— 四份 `.gd` 的**代码行 984 → 901（−83）**、`selftest` **732 → 757**；挖出 **5 处"改前就与真值不符"**（4 处修掉、1 处只登记）＋ **2 处屏表不一致**（登记不改）

- **结论**：四段流程/数据/状态判定迁回 Rust 后，四份 `.gd` 的**代码行 984 → 901（−83）**、`selftest` **732 → 757**（新增断言检查迁回后的行为）。挖出 **5 处"改前就与真值不符"**（4 处本轮修掉、1 处只登记）＋ **2 处屏表不一致**（本轮不改，逐条登记）。**本轮 diff 没有一处改到渲染路径**，像素结论与此一致。
- **证据（四段的落点与原版地址）**：**#3 屏表/切屏** `client/src/app/app.gd`（958 行）↔ `graphwar_root_n…`（`0x3af850`/`0x3b0830`）；屏名地址 `PlayScreen = 0x1bd92b`（不是再抄一遍实现），屏表成员口径见 `0x1bdb0d`/`0x1bdb18`/`0x3b3783`；**#5 连接状态机** `client/src/net/link.gd`（224 行）↔ `graphwar_client_connection_handler`（`0x48b488`/`0x48dccc`）；**#6 LAN 广播流程** `client/src/net/discovery.gd`（215 行）↔ `graphwar_lan_broadcaster_v6`（`0x3de638`/`0x3de6e4`/`0x3de7c8`；TTL 边界 = `_clock_ms - last_seen > room_ttl_ms`，三条指令 `0x3de6d4`/`0x3de6e0`/`0x3de6e8`）；**#10 战役关卡表** `client/src/app/campaign.gd`（157 行）↔ `graphwar_campaign_control::LEVEL_INFO`（`0x4ad380`；我方 `campaign_control_class.rs`（209 行）的入口 `0x417ef0`）。**地址口径 = ELF vaddr**（Ghidra/REA = ＋`0x100000`）。 · 其余指针：`fixtures/controller_migration3_ledger.tsv` `tools/truth_fixes_probe.gd` `tools/frame_capture.py` `tools/frame_diff.py` `tools/coverage_matrix.py` `tools/check_doc_refs.py`
- **档位**：四段搬迁 = `观测`（`.gd` 行数可 `git diff` 复算 ＋ 原版地址可指）；**5 处"改前就与真值不符"里 4 处 = `逐位`**（值/边界对拍）、1 处 = `推断`（只登记）。
- **遗留（按"下次该动谁"排）**：① 2 处屏表不一致（登记未改）；② `background` 这个键的来源（`docs/16` §15.10「未知③」）还没解出来 —— 原版那条分支说明屏表里**还有一个成员**；③ `ConfirmPlayE…` 那类弹窗的屏表归属与真值仍不一致。

## 119. 数据结构审计（第三轮）：`GameInfo` 的 5 个枚举字段落地 ＋ 我方 `GameInfo` **3 处形态 → 1 处**；12 条 `unknown` 用新增的 **E8 上界夹逼**攻下 4 条（1 条判 `mismatch`）；5 处重复枚举收敛 3 处

- **结论**：`GameInfo` 的 5 个枚举字段落进源码；我方 `GameInfo` 由 **3 处形态收敛到 1 处**；新增判据 **E8（上界夹逼）** 攻下 4 条 `unknown`，其中 **1 条判成 `mismatch`**（`PatternSegment`：4 偏移 `0x0/0x8/0x10/0x48`、下界 `0x50`，E8a 给出 `U = 0x50`（21 条合格源取 min）⇒ **上界=下界 ⇒ 精确 `0x50`**，但 `[0,U)` 内偏移归属**存疑、不许当结论**）；5 处重复枚举**收敛 3 处**。
- **证据（本轮用到的锚）**：`GameInfo::serialize` 唯一实现 `0x5060d0`；枚举跳表/槽 `0x9bb7f0`、`0x429320`/`0x42937a`、`0x3e2a00`、`0x45a340`、`0x5238c0`、`0x41a9d0`、`0x468d80`、`0x3d4fa0`（`Vec` 扩容闭包）、`0x4dec00`、`0x4b5df0`、`0x499740`/`0x466d20`（setup 段）、`0x4c6f40`、`0x3c2bc0`、`0x9bacb0`。 · 其余指针：`fixtures/struct_audit2.tsv` `tools/struct_audit.py` `fixtures/struct_audit_plan3.txt` `tools/ptr_slots.py` `tools/boundary_audit.py` `tools/coverage_matrix.py` `tools/docsec.py` `tools/check_doc_refs.py` `tools/bit_exact_attrib.py` `fixtures/protocol.jsonl` `fixtures/protocol_live_frames.jsonl`
- **档位**：E8 上界一律 **`推断`**；`address` 身份仍 `推断`；`PatternSegment` 那行明写"存疑、不许当结论"；本轮**没有把任何推断写成结论**。
- **遗留**：6 条仍 `unknown`（卡点已写清）；"函数不是入口"这类负结论下一轮**先做正对照**（已知有槽的函数）再下结论；`E7`/`E8` 两套窗口判据要同时给才不会误判。

## 120. `docs/guide/` 的 I 档 50 条补证据（48 条升档）—— 28 条升「逐位」/ 20 条升「观测」，并明写 2 条「不可升」的原因

- **结论**：承接 §111 的遗留（`[逐位]` 收紧后 **`I` 类 50 条没有回去补指针**）—— **48 条升档**（**28 条升 `逐位` / 20 条升 `观测`**），**2 条明写"不可升"的原因**。本轮**只改 `docs/guide/**` 的档位与出处**（＋ `docs/21`、`docs/06`），**没有改任何结论正文**。
- **证据（本轮新跑出来的值级证据，全部可复跑、不转引别人）**：真解析器 tag 流 vs 真求值器的对照表（`fixtures/parse_matrix_truth.tsv` ＋ `fixtures/parse_matrix.jsonl`）；采样器常量槽 `0x19fbc8`/`0x19fd40`/`0x19fc78`/`0x19f8c0`/`0x19fc00`/`0x19fb30`/`0x19f6d8`/`0x19f478`/`0x1c4347`/`0x1c4342`/`0x1c25b6`/`0x1bcaa0`（写者 `0x4ae0c3 mov $0x20`）/`0x1bfe28`/`0x1bc3bc`/`0x1bc3a9`/`0x1bc3b0`/`0x1bc3b7`；解析/求值器 `0x4ed670`/`0x4eb9d0`（`0x4ed7ce`/`0x4ed831`/`0x4ed884`/`0x4eb887`/`0x4eb830`/`0x391240`/`0x329544`/`0x32994c`）；掩膜/障碍 `0x3c2530`/`0x3c5f70`/`0x3c602a`/`0x3c2bc0`/`0x4f11e0`/`0x4f15b0`/`0x4b9ab8`/`0x4b9ac0`/`0x19fb68`/`0x19fc80`；弹道/浮点常量 `0x3f847ae147ae147b`/`0x400921fb54442d18`/`0x4050000000000000`/`0x0000000000000000`/`0x3feaed548f090cee`… · 其余指针：`tools/parse_matrix.py` `fixtures/parse_matrix.jsonl` `fixtures/parse_matrix_truth.tsv` `tools/bitexact_run.py` `tools/addr_probe.py` `tools/doc_cite_check_docs3.py` `tools/docsec.py` `tools/check_doc_refs.py` `fixtures/guide_evidence_plan.tsv` `fixtures/ai_params_crosscheck.tsv` `fixtures/bit_exact_sweep_diffs.md` `0x3c264c` `0x3c25bd` `0x3c262f` `0x3c26f0` `0x3c2734` `0x3c276f` `0x3c287d` `0x3c2881` `0x3c2890` `0x3c2898` `0x3c28a0` `0x3c28a6` `0x3c28ac` `0x3c28b4` `0x3c28bc` `0x3c28d9` `0x3c2aca` `0x3c2ace` `0x3c2b5d` `0x3c293f` `0x3c27e6` `0x3c29d1` `0x3c2990` `0x3c2a1c` `0x3c2cd6` `0x3c27ee` `0x3c27f2` `0x3c2840` `0x51bbde` `0x51c014` `0x51c304` `0x51c63f` `0x51c8f9` `0x51d8ad` `0x51dbf9` `0x51e160` `0x51b7cf` `0x51d398` `0x51b7b6` `0x51c3ab` `0x51c6e6` `0x51c9a0` `0x51c3dc` `0x51c717` `0x51c9d1` `0x51bccf` `0x51bcd3` `0x4ef1bb` `0x4ef1c1` `0x4ef2de` `0x4ef13e` `0x4ef141` `0x4ee24e` `0x4ee254` `0x4ee2c0` `0x4ee9a0` `0x4eea29` `0x4ee9db` `0x4eeab2` `0x4eeaf1` `0x4ee113` `0x4ee115` `0x51b0eb` `0x51b079` `0x51b108` `0x19f110` `0x51b10d` `0x51d312` `0x51d080` `0x4ebbe0` `0x4f4440` `0x3e3d95` `0x3e3daa` `0x3e3dc3` `0x3e4573` `0x3e45a3` `0x3e45c7` `0x3e4570` `0x460c20` `0x9bafe8` `0x8f3a20` `0x8f5bf0` `0x9bc250` `0x9baca8` `0x417ef0` `0x456381` `0x475a91` `0x48dd1c` `0x48dd24` `0x48de10` `0x48de18` `0x518496` `0x518499` `0x51849c` `0x51849f` `0x440e50` `0x440e54` `0x440e90` `0x470989` `0x4709f1` `0x4709fb` `0x470a04` `0x470a61` `0x470a6e` `0x51e54f` `0x5ef22c` `0x5ef230` `0x5ef234` `0x5ef239` `0x5ef2b0` `0x5ef2e3` `0x6ef230` `0x4b317f`
- **档位**：28 条 `逐位`（值级对拍）、20 条 `观测`（地址/结构/样本统计）；2 条不可升 = `观测`/`推断` 且写明缺什么。
- **遗留**：§120.3 的两条矛盾 ＋ 一条折叠结论**需 lead 裁决后改 `guide/02` 正文**（本轮没权限）。

## 121. 上一轮 §117 的 **13 条引文级真错** ＋ **6 条结论级**逐条反汇编复核后**全部改正**；引文机核从 19 篇扩到**全 `docs/`（190 篇 / 1 771 条）** —— 全仓仍有 **65 条地址级 ＋ 74 条操作数级**机器可疑（已就地声明 35 / 写法口径 17 / 真错待修 7 / 未定案 6）

- **结论**：**T70 名单的 13 条引文级全部成立、没有一条被证伪**，6 条结论级现行真值也**全部与之一致（6/6 已改）**。机核面从 19 篇扩到 **全 `docs/`：190 篇 / 1 771 条**，全仓仍有 **65 条地址级 ＋ 74 条操作数级**机器可疑，其中**已就地声明 35 / 写法口径 17 / 真错待修 7 / 未定案 6**。纪律：**上一轮给的真值是"线索"不是"结论"** ⇒ 本节每一条都自己反汇编复核过再改。
- **证据（13 条引文级，逐条已改）**：AI 适应度两支 `0x51ae4c`/`0x51ae5d`、`0x51ae51`/`0x51ae53`、`0x51ae62`/`0x51ae69`/`0x51ae58`、`0x51ae40`、`0x51ae21`/`0x51ae5a`；胜负 `0x46f310`（`dis` 得 `0x46f32a mov rdi,r14`）/`0x46f32a`→`0x46ee00`、`0x46f32d`、`0x475bf3`→`0x473520`、`0x475bf6`、`0x475be8`；回合 `0x472948`、`0x472930`；arm64 `0x3b5870`/`0x3b5878`/`0x3b587c`、`0x3b5404`/`0x3b5408`/`0x3b55c8`/`0x179000`；`0x3c28a0`→`0x3c28ac andpd xmm0,[rip-0x226864]`（`0x3c28b2` 无输出＝落在指令内，`0x226864` 是位移槽）/`0x3c28b2`/`0x3c28b3`/`0x3c28a0`、`0x19c050`；`0x4b60c9`/`0x4b60ce`/槽 `0x9bb000`→`0x8925f0`、`0x4b68de`/`0x4b68e1`；`0x51a5b1`/`0x51a5bb`/`0x51a570`/`0x51a577`/槽 `0x9bac80`→`0x3d3530`；`0x3c27ee`/`0x3c27f2`/`0x3c2840`；`0x4659db`/`0x4659d6`/`0x4659d4`；`0x4ee113`/`0x4ee115`/`0x32994c`/`0x1c47d0`；`0x48de10`/`0x48dd1c`/`0x48de18`/`0x48dd24`；`0x518499`/`0x518496`/`0x51849f`/`0x51849c`；`0x440e50`/`0x440e54`/`0x440e90`/`0x9baca8`；`0x470989`/`0x4709f1`/`0x4ef13e`/`0x4ef141`/`0x3c2995`/`0x4b317f`… · 其余指针：`0x4b9ab8` `0x4b9ac0` `0x19fb68` `0x19fc80` `tools/doc_cite_check_docs3.py` `fixtures/doc_cite_check_alldocs.tsv` `tools/addr_probe.py` `tools/loc_xrefs.Elf` `tools/coverage_matrix.py` `fixtures/callgraph_fingerprint.tsv` `fixtures/guardrails.json` `0x5ef230` `0x5ef22c` `0x5ef234` `0x5ef239` `0x5ef2b0` `0x5ef2e3` `0x470a04` `0x470a61` `0x4709fb` `0x470a6e` `0x456381` `0x51e54f` `0x4ebbe0` `0x4f4440` `0x51b108` `0x6ef230`
- **档位（本轮自评）**：13 条引文级 ＝ `观测`（每条附原始指令字让读者自己复算）；6 条结论级 ＝ `逐位`；****地址口径一律 ELF vaddr**（Ghidra/REA 的 `FUN_xxxx` 要 `+0x100000`，本节**没有**一处用 Ghidra 口径）…
- **遗留**：本节其余未定项仍标 `未知`/`推断`，缺什么逐条见上述台账。

## 122. 第四批 S-self 换真值 —— `protocol.rs` 的**175 帧真 wire 字节**、`broker.rs` 的 **52 帧线上 `GameInfo`**、`turn_manager`/`sim_turns` 的**冻结语料回合**、`crash_reporter` 端口升**逐位**、`win_rule` 空局拿到**指令级分支**

- **结论**：五块 S-self 换成外部真值：`protocol.rs` **175 帧真 wire 字节**、`broker.rs` **52 帧线上 `GameInfo`**、`turn_manager`/`sim_turns` 的**冻结语料回合**、`crash_reporter` 端口升**逐位**、`win_rule` 空局拿到**指令级分支**。**真 bug 0 条**；但**证伪了 2 条旧结论**（上一轮记的两条「换不了」前提）。
- **证据（锚点）**：胜负/空局分支 `0x473520`/`0x47366e`/`0x4735a9`/`0x4735ae`/`0x4735b1`/`0x473676`、`0x4759f0`/`0x475a80`、`0x463f2f`/`0x463fd0`；`broker`/wire `0x4628d0`、魔数 `0x9bbcccff8e913e1e`/`0xe679523a2ed4a5ff`；`crash_reporter` `0x4ca8b4`/`0x4cab30`/`0x4cab64`/`0x4cac88`；回合/时钟 `0x3d7a40`/`0x3d793c`、TTL `0x3de6e4`、`0x46e7a0`。 · 其余指针：`tools/gen_test_expectations4.py` `fixtures/test_expectation_truth4.tsv` `fixtures/test_expectation_plan4.tsv` `fixtures/ai_gen_parity.tsv` `fixtures/protocol_match.jsonl` `fixtures/protocol_live_frames.jsonl` `fixtures/guardrails.json` `tools/docsec.py` `tools/check_doc_refs.py`
- **档位**：wire 字节与 `GameInfo` 帧 = `逐位`（逐字节）；冻结语料回合 = `观测`；`crash_reporter` 端口 = `逐位`；`win_rule` 空局 = `观测`（指令级分支）。
- **否证（两条前提被推翻）**：① 上一批记「`broker.rs` 换不了」—— **全被证伪**（52 帧线上 `GameInfo` 就在 `fixtures/protocol_live_frames.jsonl` 里）；② `docs/98` §7 的伪代码注释 `if n == 0 { return None }  // 不发 TurnInfo` **被语料证伪**（空局也发）。另有 `crash_reporter` 端口由 `推断` 升 `逐位`。
- **遗留**：还剩一批 S-self 未换，下一批仍按「被测对象有没有二进制对应物」排；`broker` 的键序与空白仍**没有抓包样本**（`推断`）。

## 123. F3 重活：`evolutionator` / `root_node` / `lan_vbox` 三模块 **35 条 F3 缺口**的逐指令判决 —— 只有 **2 条**是模块业务函数（已落码，函数级 **275 → 277**/527），**12 条查明是 std 排序单态化、21 条是 gdext 宏产物**

- **结论**：三模块 35 条 F3 缺口逐指令判决后，**只有 2 条是真业务函数**（已落码，函数级 **275 → 277**/527）；**12 条查明是 std 排序单态化**、**21 条是 gdext 宏产物** ⇒ 这 33 条**不该我们手写**（口径问题，不是工作量）。
- **证据（判定锚点）**：排序单态化族 `0x4600e0`（体内 `0x46012b`/`0x460144`/`0x460162`/`0x4601d3`，常量串 `0x1b6aeb`）、`0x41a9d0`；gdext 宏产物族 `0x4b1f60`/`0x3aa6a0`/`0x3b5910`/`0x4e3b00`/`0x40e650`/`0x40dac0`/`0x3aa820`/`0x3b56c0`/`0x3b5ce0`/`0x4e3c80`/`0x4e8f80`/`0x4e91d0`/`0x4e9380`/`0x4e9590`/`0x3b6e00`/`0x3b6ed0`/`0x3b7020`/`0x514a10`/`0x9513d0`/`0x951310`/`0x3b8a00`/`0x3a54e0`/`0x3a5660`/`0x426430`/`0x433c00`/`0x3b6190`/`0x3b6430`/`0x500070`/`0x5005b0`/`0x4dec00`/`0x3afcf0`/`0x3afe8d`/`0x3b4ec0`/`0x3b5288`/`0x3afcfc`/`0x3afd06`/`0x3afdde`/`0x3afddb`/`0x3b5093`/`0x3b2130`/`0x3b3ad4`/`0x3b50d4`/`0x3b4f10`/`0x3b4fc3`/`0x3b00d0`；判别值与槽 `0x8000000000000000`、`0x46be70`、`0x4183b0`、`0x393128`、`0x1a95d0`、`0x9c18f0`、`0x9ba9c0`→`0x9c3988`（gdext 注册表单例）、`0x951338`、`0x47dec0`、`0x19f6d0`；机判假抬过的 5 条 `0x41a9d0`/`0x4600e0`/`0x481140`（F3→F1）；AI 侧 `0x51b440`/`0x51d080`/`0x51a750`；数学 `0x4eb9d0`/`0x4ebbe0`。 · 其余指针：`fixtures/f3_heavy_anchors.tsv` `tools/function_coverage.py` `fixtures/function_coverage.tsv` `tools/boundary_audit.py` `fixtures/boundary_audit.tsv` `tools/addr_probe.py` `tools/coverage_matrix.py` `tools/docsec.py` `tools/check_doc_refs.py` `tools/bit_exact_attrib.py`
- **档位**：2 条业务函数落码 = `观测`；33 条"不该手写"的归类 = `观测`（形态特征 ＋ 宏标记可复验）；每条判据逐条在 `fixtures/f3_heavy_anchors.tsv`。
- **遗留**：这 33 条的归类要回写进 `na` 台账（属别的任务范围）；下一轮重活应优先"有真业务迹象"的那 2 条之外的候选，别再在宏产物上耗。

## 124. `_scaffold/protocol.rs` 解析入口**全盘审计 + 收严**：51 个入口里 **33 处子串式 / 3 处宽容语法 / 1 处半严**，逐个收严后 `Broadcast::parse` 在 **protocol.rs 层**就拒变体 B（`is_bare_object()` 删除）

- **结论**：`_scaffold/protocol.rs` 的 **51 个解析入口**全盘审计：**33 处子串式匹配、3 处宽容语法、1 处半严**；逐个收严后 `Broadcast::parse` **在 protocol.rs 层就拒掉变体 B**（`is_bare_object()` 删除）。收严方向是"宁拒不猜" —— 真流量里不会有非法帧/未知字段。
- **证据（枚举单态与槽，收严即按这些形状判）**：`0x3cb330`、`0x3cb560`（`AxisMode`）、`0x3cb670`（`FunctionMode`）、`0x3cbce0`（`TimeMode`）、`0x3cbf70`（`TurnMode`）、`0x3cbe80`、`0x3cc260`（`GameState`）；逐入口台账 `fixtures/protocol_parse_audit.tsv`（51 行，每行给"原判据 → 收严后判据 → 真实帧是否仍通过"）；真帧 `fixtures/protocol_live_frames.jsonl`。 · 其余指针：`fixtures/protocol_parse_audit.tsv` `tools/selftest.gd` `tools/boundary_audit.py` `tools/coverage_matrix.py` `tools/docsec.py` `tools/check_doc_refs.py`
- **档位**：收严后仍能解析全部真帧 = `观测`（真帧全过 ＋ 反面对照：造一个变体 B 必须被拒）。
- **遗留**：`src/graphwar_game_server.rs:274` **仍用宽容版**（该文件不在本轮范围）⇒ 同一份契约在源码里还有第二份宽容实现，需另派一条收口；`0x3cbe80` 那个枚举的成员名仍 `未知`。
- **否证（上一轮说法本轮成立）**：「`Broadcast::parse` 是子串查找式、变体 B 会漏」**成立** —— 基线 `38f217e` 上 `broadcast_parse_rejects_…` 实测**红**，本轮据此把 33 处子串式逐条收严。

## 125. `docs/guide/02` 三处真值更正 —— `-x^2` 是 `-(x²)`、`sin^2(x)` 的中间结构、**「常量折叠」挂错了地址**（真折叠在 `0x4ebbe0`，只在函数进化器里跑）

- **结论**：`guide/02` 三处真值更正（三处原句都保留 ＋ 加更正批注）：① `-x^2` 是 **`-(x²)`** 不是 `(-x)^2`；② `sin^2(x)` 的**中间结构**写法要改（值不变）；③ **「常量折叠」挂错了地址** —— 真折叠在 **`0x4ebbe0`**（`MathFunction::simplify_recursive`），而且**只在函数进化器里跑**。
- **证据（三处都指到指令/常量槽）**：折叠器 `0x4ebbe0`（入口 `0x4eb920`，体内 `0x4eb864`/`0x4eb868`/`0x4eb86b`/`0x4eb86e`/`0x4eb878`/`0x4eb87b`/`0x4eb87e`/`0x4eb887`/`0x4eb88c`/`0x4eb890`/`0x4eb894`/`0x4eb899`/`0x4eb8c0`/`0x4eb8d8`/`0x4eb8c0`/`0x4eb965`/`0x4eb94f`/`0x4eb985`/`0x4eb96a`/`0x4eb95a`/`0x4ebe11`/`0x4ebe1f`/`0x4ebcbf`/`0x4ebd92`/`0x4ebda2`/`0x4ebdbf`/`0x4ebdca`/`0x4ebde3`/`0x4ec154`/`0x4eb86a`）；`-x^2` 的符号/平方常量 `0x4000000000000000`(2.0)/`0xc022000000000000`(−9.0)/`0x4022000000000000`(9.0)/`0x3f94648f687dd0a8`/`0x4008000000000000`(3.0)/`0xdeadbeef`（哨兵）；解析/求值 `0x4eb830`/`0x4ed670`/`0x4eb9d0`；NaN 常量 `0x7ff8000000000000`、`0x0000000000000000`；槽 `0x9bc250`/`0x9bc258`/`0x1c3c24`/`0x1c3d5c`；调用者 `0x51d312`/`0x51d080`/`0x51d2fc`/`0x51d308`/`0x51d318`/`0x51b440`/`0x51b993`/`0x51bdd7`/`0x51d3c5`/`0x51e564`/`0x4f56f7`。 · 其余指针：`fixtures/parse_matrix_truth.tsv` `tools/bitexact_run.py` `tools/addr_probe.py` `fixtures/unnamed_attrib.tsv` `fixtures/callgraph_roles_control.tsv` `fixtures/name_to_addr.tsv` `fixtures/windows_name_to_addr.tsv` `fixtures/function_coverage.tsv` `tools/docsec.py` `tools/check_doc_refs.py`
- **档位**：三处更正 = `逐位`（值/位型 ＋ 指令地址）；"只有进化器调折叠" = `观测`（调用者集合可复算）。
- **遗留**：`guide/02` 的**结论正文**按授权只能批注不能改 ⇒ 需 lead 裁决后改正文（与 §120 的两条矛盾是同一批）；`0x4f56f7` 那个调用者身份仍 `推断`。

## 126. `_scaffold` 台账**重算**（802，不是 736）＋ C 档**收口 10 条登记 / 7 处 commit**（真值各留一处）＋ D 档 13 条**裁决 7 定 A、6 仍不可判**

- **结论**：`_scaffold` 生产函数台账**重算为 802**（上一轮报的 736 是搬运后的旧值，口径不同）；C 档（同一条规则的第二份实现）**收口 10 条**、拆成 **7 处 commit**（每处只留一份真值）；D 档 13 条**裁决：7 条定为 A（真属 scaffold）、6 条仍不可判**（含 T36 判 B16 vs T57 判 A 的那条冲突裁决）。
- **证据（口径与判据）**：`tools/scaffold_triage.py`（产出 `fixtures/scaffold_triage2.tsv`，逐函数 A/B/C/D）；重算基准 = `tools/audit_src.py scaffold` 的同口径；**"无规则可收口、不升 C"这条判据由 `--identical` 机核**（不再靠一句话解释）。收口实例：`join_text`（上一轮明写"没做"）→ 新建唯一一份 `_scaffold/api.rs::join_text`（`#[cfg(feature="gdext-bindings")]`），`src/graphwar_button.rs` 与另一处改调它；`0x470840`/`0xfe502a`/`0x1bf7d7`（一 tick = 16 666 666 ns 的编码）；时钟族 `0x3d7950`/`0x3d76f0`/`0x3d9590`/`0x3dcbb0`；`setup_control` 族 `0x4c70f2`/`0x4c6f40`/`0x4c69a0`/`0x4c6cc0`；AI 适应度项 `0x51ae4c`/`0x51ae5d`/`0x51a750`/`0x51b440`、`0x19fb30`、`0x51ab35`/`0x51aed6`/`0x51aee2`/`0x51b0d9`。 · 其余指针：`tools/scaffold_triage.py` `fixtures/scaffold_triage2.tsv` `tools/audit_src.py` `tools/addr_probe.py` `tools/loc_xrefs.py` `fixtures/name_to_addr_v2.tsv`
- **档位**：A/B/C/D 分档 = `观测`（逐函数可复算）；**6 条不可判 = `未知`**（缺什么逐条写在 TSV）。
- **遗留**：6 条 D 档仍不可判（卡在缺元数据）；`fe502a` 那个编码与"一 tick"的换算要点在 §111 也引过一次，两处口径一致。

## 127. 数据结构审计（第四轮）：两处带 impl 的**重复枚举全部收敛**（`AxisMode`/`TimeMode` 各 2→1）＋ `GraphwarPlane` 构造点与**精确尺寸 0x110** 拿到 ＋ `AxisDrawer`/`GraphicsManager` 的「0 调用 0 槽」**被正对照证伪**；`PatternSegment` 的 `mismatch` **判为窗口归属证伪、作废**

- **结论**：两处带 `impl` 的重复枚举**全部收敛**（`AxisMode` 2→1、`TimeMode` 2→1）；`GraphwarPlane` 的**构造点**与**精确尺寸 `0x110`** 拿到（E8b 完整版，上一轮只做到 E8a/E8c）；`AxisDrawer`/`GraphicsManager` 的「**0 调用 0 槽**」负结论**被正对照证伪**（函数指针派发，直接调用为零不代表没被使用）；`PatternSegment` 那条 `mismatch` **判为窗口归属证伪、作废**。
- **证据（枚举收敛与 Plane 尺寸）**：`AxisMode` 单态 `0x3cb560` → 变体串 `0x1be124`；`TimeMode` 单态 `0x3cbce0` → `0x1c6350`、跳表 `0x518a10`；`GraphwarPlane` 构造点族 `0x4b7380`（`init`）/`0x4b5df0`、尺寸证据 `0x420d80`/`0x420dca`/`0x412510`/`0x414ba0`/`0x4c9190`、槽 `0x9bb730`；`AxisDrawer` 族 `0x4e70c0`/`0x4e7260`/`0x4e7470`/`0x4e76c0`/`0x4e05b0`/`0x4e01f0`/`0x42f010`/`0x3e9a30`/`0x3e9cc0`；`GraphicsManager` `0x469390`/`0x451303`/`0x4500c0`；`0x3c2bc0`/`0x3c2530`/`0x3c5c50`/`0x3c5f70`（弹道/掩膜）；`0x471825`/`0x470eb0`/`0x51a9a1`/`0x51a750`/`0x471553`（评分）；`0x4126df`/`0x412704`/`0x412709`/`0x412723`/`0x41272f`（Plane 构造体内）；`0x517d73`/`0x517690`/`0x3d5260`/`0x3d528c`/`0x3d5296`/`0x3d4fa0`/`0x3d50a7`/`0x3d50b2`（客户端/记录器）；`0x5060d0`（`GameInfo::serialize`）/`0x3cbab0`/`0x3cbb73`/`0x3cbdb0`/`0x457790`（`address` 枚类型）；`0x466d20`/`0x4661a0`（`setup_level` 族）。 · 其余指针：`tools/struct_audit.py` `fixtures/struct_audit_plan4.txt` `fixtures/struct_audit4.tsv` `tools/ptr_slots.py` `tools/addr_probe.py` `fixtures/name_to_addr_v2.tsv` `fixtures/sym_match.tsv` `tools/boundary_audit.py` `tools/coverage_matrix.py` `tools/docsec.py` `tools/check_doc_refs.py`
- **档位**：枚举收敛与 Plane 尺寸 = `观测`（尺寸有 E8b 双边界）；「0 调用 0 槽」的**更正** = `观测`（正对照成立）；`address` 的类型身份仍 **`推断`**。
- **证伪的具体形状（正对照怎么做的）**：拿**已知有槽**的函数做正对照（`0x9bacb0`/`0x9bb7f0`/`0x42937a`），证明扫描器**能**发现槽；于是"0 调用 0 槽"必须改口成"**只在函数指针派发里被调用**"。
- **遗留**：接上一轮的 6 条遗留（本轮清 2 条）；`PatternSegment` 的窗口归属**存疑、不许当结论**；`AxisDrawer` 的真实调用面仍只有派发层能指。

## 128. F3 落码第七批：六个模块 **35 条** F3 缺口函数的指令级复原 —— 函数级复原率 **275/527 → 310/527（58.8 %）**、F3 **155 → 120**；并解开 `delete_token_*` 的 token 长度判据

- **结论**：六个模块的 **35 条 F3 缺口**函数按指令落码，函数级复原率 **275/527 → 310/527（58.8 %）**、`F3` **155 → 120**；并解开 `delete_token_at_caret`/`delete_token_after_caret` 的 **token 长度判据**（`0x7ffffffb`/`0x7ffffffc`/`0x7ffffffd`/`0x7ffffffe` 四个哨兵值与 `0xFFFFFFFF` 边界）—— 判据是"**长度上限按哨兵编码分档**"，不是单一常量。
- **证据（六模块的锚点）**：`function_input` 侧 `0x4f44c0`/`0x4f462a`/`0x4f4633`/`0x4f46a2`/`0x4f4753`/`0x4f4801`/`0x4f4870`/`0x4f48ad`/`0x4f48c7`/`0x4f4a60`/`0x4f4fcf`/`0x4f4f97`/`0x4f4620`/`0x4f48e0`（`0x74727173` = ASCII 串、`0x9bc318` 槽、`0x4f4410` 起点）；引擎连接包装族 `0x3aaea0`/`0x3aaf47`/`0x3ab290`/`0x3ab390`/`0x3ab490`/`0x3ab690`/`0x3ab790`/`0x3ab890`/`0x3ad570`/`0x3ac770`/`0x3af0a0`/`0x3ac3e0`/`0x3ace90`/`0x3ac050`/`0x3adc50`；drawer 族 `0x4b2260`/`0x4b23e0`/`0x4bc490`/`0x4bc6b0`/`0x4bc860`/`0x4bcab0`/`0x4bd650`/`0x4bd800`/`0x4bda50`/`0x4d7bc0`/`0x4d7d40`/`0x4e6dc0`/`0x4e6f40`/`0x4e9ee0`/`0x4ea080`/`0x4ea2d0`/`0x4e0e60`/`0x4e0fe0`/`0x4e8230`/`0x4e83d0`/`0x4e8580`/`0x4e5100`/`0x4e5280`/`0x4e9af0`/`0x4e9730`/`0x4e98e0`；静态槽 `0x9c0e40`/`0x9c0e48`/`0x9c0e58`/`0x9c0e60`/`0x9c0e80`/`0x9c0eb8`/`0x9c0ef0`/`0x9c0f98`/`0x9c1040`/`0x9c1078`、`0x9ba2f8`、`0x40e620`、`0x3e90f0`；光标 `0x4f3210`/`0x4f3910`。 · 其余指针：`fixtures/f3_rest_anchors.tsv` `tools/function_coverage.py` `fixtures/function_coverage.tsv` `tools/boundary_audit.py` `fixtures/boundary_audit.tsv` `tools/addr_probe.py` `tools/arm64_sym.py` `tools/coverage_matrix.py` `tools/docsec.py` `tools/check_doc_refs.py`
- **档位**：35 条 = `观测`（FDE ＋ 指令）；token 长度判据 = `观测`（四个哨兵立即数可指，但"每档对应哪个业务上限"仍**推断**）。
- **遗留**：哨兵档与业务上限的映射未全定（逐条在 `fixtures/f3_rest_anchors.tsv` 的"缺什么"列）；arm64 侧符号由 `tools/arm64_sym.py` 补。

## 129. F3 度量口径审计：153 条 F3 里**只有 53 条是真缺口**、**88 条不该我们手写**（12 std 单态化 ＋ 69 gdext 宏产物 ＋ 7 泛型实例）、12 条判不了 ⇒ 剔除 `na:*` 后复原率 **277/439 = 63.1 %**（现行 `277/527 = 52.6 %` 是**虚低**）

- **结论**：153 条 `F3` 逐条分诊后 **只有 53 条是真缺口**；**88 条不该我们手写**（**12 条 std 排序/迭代单态化 ＋ 69 条 gdext 宏产物 ＋ 7 条泛型实例**）、**12 条判不了** ⇒ 剔除 `na:*` 后复原率 **277/439 = 63.1 %**，现行 `277/527 = 52.6 %` 属**虚低**（把编译器产物也算成待写函数）。
- **证据（69 条 gdext 宏产物的代表锚）**：`0x4b1f60`/`0x4e3b00`/`0x4e3c80`/`0x3b6e00`/`0x3b6ed0`/`0x3b7020`/`0x3b70b0`/`0x3aae60`（与 `0x3aaea0` 逐字节比只差 26 字节 = 13 处 `rip` 相对位移）/`0x3aa6a0`/`0x426430`/`0x433c00`/`0x3b6190`/`0x3b6430`/`0x3aafa0` 族、`0x3afcf0`/`0x3b4ec0`/`0x3b00d0`/`0x4dec00`/`0x500070`/`0x5005b0`/`0x4bbcc0`；std 单态化 `0x4600e0`/`0x519630`/`0x519840`/`0x4ee720`/`0x4eb86a`/`0x4eb94b`/`0x4ebb68`/`0x4eccb3`；泛型实例 `0x5153f0`/`0x520100`/`0x44e8f0`/`0x44f990`；判不了的常见原因 = 同体多实例（`0x3c2bc0`/`0x4661a0`/`0x51d080`/`0x51b440`/`0x477fa0`/`0x478010`/`0x4764b0`/`0x4765f0`/`0x477410`/`0x4737a0`/`0x473e50`/`0x475590`/`0x3d4fa0`/`0x3e2830`/`0x4500c0`/`0x4d3180`/`0x4c5c00`/`0x4c5cb0`/`0x4c5d60`）；ASCII/串字面量 `0x1bd8f2`/`0x1bd8fc`。 · 其余指针：`0x9ba9c0` `0x9c3988` `0x9bb730` `fixtures/f3_triage_plan.txt` `fixtures/f3_triage.tsv` `tools/f3_triage.py` `tools/function_coverage.py` `tools/addr_probe.py` `fixtures/f3_heavy_anchors.tsv` `fixtures/function_coverage.tsv` `tools/docsec.py` `tools/check_doc_refs.py`
- **档位**：88 条"不该手写"与 53 条真缺口 = `观测`（形态可复验）；12 条判不了 = `未知`（缺"能区分同体实例"的证据）。
- **遗留**：12 条判不了下一轮要么补 `Location` 轴、要么归 `na`；这 88 条要回写进 `na` 台账（跨任务）。

## 130. `--flow replay`/`--flow match` 的**停帧时机**钉成「按 tick 停帧」—— `replay_play`/`replay_end` 三轮**逐 px 相同**（856 px = 0.0384 %），§118 那个 1126/856 的互换是**我方多画的一根闪烁光标**

- **结论**：把停帧时机从"按墙钟"改成**按 tick 停帧**后，`replay_play`/`replay_end` **三轮逐 px 相同（856 px = 0.0384 %）**；§118 那个 **1126 / 856 的互换**根因找到 —— **`1126 = 856 + 270`，那 270 px 是我方回放屏多画的一根闪烁光标**，与"停帧时机"无关。
- **证据**：停帧判据锚 `0x519530`（`GraphwarTickHandler` 侧）/`0x519840`；预注册 `fixtures/frame_capture_freeze_plan.txt`；结果表 `fixtures/pixel_freeze_results.tsv`；阈值 `fixtures/frame_diff_thresholds.txt`。 · 其余指针：`tools/frame_capture.py` `tools/frame_diff.py`
- **档位**：三轮逐 px 相同 = `观测`（真帧逐像素）；"270 px = 光标"= `观测`（bbox 可量），但**光标是否该画**在 §135 被进一步**证伪**（原版也画那根光标）。
- **遗留**：判据已钉成预注册值，下一个改这条流程的人**必须照它停帧**，否则量的是停帧时机、不是渲染差异。

## 131. 评分核心真值对拍（unicorn 直调 `0x51a750`）：`fitness_eval` **错两处**（命中项带符号 ＋ `−dist`）、`ai_explain` 的**公式**是对的；顺带把 C07 的"分数算术"收成唯一一份

- **结论**：unicorn 直调评分核心 `0x51a750` 做真值对拍：**`fitness_eval` 错两处** —— ① **命中项要带符号**（异队 +1 / 同队 −1，不是恒正），② 分数里含 **`−dist`** 项；**`ai_explain` 的公式是对的**。这次隔离执行**推翻了上一轮"不可隔离执行"的判决**（`isolated_impossible` 不再成立）。
- **证据（评分核心的写回与算术）**：唯一累加点 `0x51acc8`（`0x51acc1` 取 `payload>>32`、`0x51acd1`）；符号两支 `0x51ae21`/`0x51ae4a`/`0x51ae4c`/`0x51ae51`/`0x51ae5d`/`0x51ae62`/`0x51ae69`；命中外加项 `0x51b066`/`0x51b06b`/`0x51b075`/`0x51b079`/`0x51b087`；算术链 `0x51b08f`/`0x51b0a1`/`0x51b0ad`/`0x51b0b1`/`0x51b0b9`/`0x51b0bd`/`0x51b0eb`/`0x51b0ef`/`0x51b0f8`/`0x51b0fb`/`0x51b0fe`/`0x51b100`、`0x51b063`–`0x51b108` 尾段；sret 写回 `0x51b111`；常量槽 `0x19fc00`(2e6)/`0x19f6d8`(100.0)/`0x19f478`/`0x19fb30`；`esi` 源 `0x51ae21` 族与 `0x51ab35`/`0x51ab6c`/`0x51ab78`/`0x51ab84`/`0x51ab3b`/`0x51abaa`/`0x51abae`/`0x51abb1`/`0x51abb3`/`0x51a9a1`/`0x51a830`/`0x51aef0`/`0x51aef9`/`0x51aee2`/`0x51b0d9`/`0x1c63a0`（串）；结果项 kind/来源 `0x3c2bc0`/`0x3c38d7`/`0x3c38e1`/`0x3c439c`/`0x3c3dea`/`0x3c4323`（`0x7fefffffffffffff`/`0xFFFFFFFF` 为边界常量）；槽 `0x9bacb0`；引擎侧 `0x47dec0`/`0x497410`/`0x8f5cc0`/`0x8f5db0`/`0x907300`/`0x4413b0`/`0x45fd30`/`0x528070`。 · 其余指针：`tools/score_truth.py` `fixtures/score_truth.tsv` `fixtures/score_truth_synth.tsv` `fixtures/score_truth` `tools/gen_test_expectations` `tools/bit_exact_attrib.py` `fixtures/bit_exact_sweep.tsv` `tools/boundary_audit.py` `tools/coverage_matrix.py` `tools/docsec.py` `tools/check_doc_refs.py`
- **档位**：两处错误与 `ai_explain` 正确 = **`逐位`**（unicorn 直调真二进制、逐值对拍）；"结果项模型"是**声明的假设不是结论**（见上列 kind 来源）…
- **遗留**：`esi` 触发条件未解；`fitness_eval` 的两处修正已落码但**没有独立语料能覆盖该分支**（40 s hook 里 0 次）。

## 132. 函数级复原率加 `na` 口径 ＋ P2 负向排除 —— 招牌数里 **33 条是假抬**，三口径 **A `279/527 = 52.9 %` · B `279/439 = 63.6 %`（招牌）· B′ `279/446 = 62.6 %`**；旧口径 `--no-na` **逐字节不变**

- **结论**：`312/527 = 59.2 %` 这个招牌数里的 **312 有 33 条是假的** —— 它们是判 `na:*`（标准库单态化 / gdext 宏产物 / 同体泛型实例）的地址，却因为**出现在我方文件顶部的"台账注释块"里**被 P2（地址指认）当成"有实现"。清掉后 F1 = **279**，分母按同一批 na 修正为 439 ⇒ 诚实招牌 = **`279/439 = 63.6 %`**；另两口径 **A `279/527 = 52.9 %`**、**B′ `279/446 = 62.6 %`**；旧口径 `--no-na` **逐字节不变**。
- **证据（其余读数）**：`na:std-mono` 实测 4 条（`0x41a9d0`/`0x41ab40`/`0x4600e0`/`0x4602f0`）**只命中 2 个**；`--no-na` 路（F1/F2/F3/F4 = `312/97/118/0`、A = `312/527`）与旧版逐字节一致。 · 其余指针：`0x3c2bc0` `0x41a9d0` `0x4600e0` `0x481140` `0x51d080` `0x51b440` `tools/function_coverage.py` `tools/f3_triage.py` `fixtures/f3_triage.tsv` `fixtures/function_coverage_na_plan.txt` `tools/coverage_matrix.py` `tools/struct_audit.py` `tools/docsec.py` `tools/check_doc_refs.py` `fixtures/function_coverage.tsv` `fixtures/boundary_audit.tsv`
- **档位**：三口径读数 = `观测`（生成物可复算）；`na` 类别 = 人工裁决（`观测`）；**"负向排除对 T71 那 5 条"的覆盖率 = 3/5**（`观测`，缺口已登记）。
- **遗留**：① T82 台账的 53 条 `real-missing` 里有 2 条已被 T80 落码（`0x4f44c0`/`0x4f4a60`）—— 台账未刷；② 另 2 条挡不住；③ 下一轮应让 `f3_triage` 跳过 `na` 列非缺省的行（那一行是别人的工具）。

## 133. `GraphwarGameRecorder` 按二进制改到 **0x38**（Vec ＋ 自指 `Weak` ＋ `Rc` ＋ `Weak` ＋ u8）—— **证伪**上一轮的「0x50 = 结构体 = 3×24B 字段 ＋ byte@0x48」；`save_game` 落盘字节冻结后**逐字节未变**

- **结论**：`GraphwarGameRecorder` 的真尺寸是 **`0x38`**，字段序列 = `Vec` ＋ **自指 `Weak`** ＋ `Rc` ＋ `Weak` ＋ `u8`；⇒ **证伪**上一轮判的「`0x50` = 结构体 = 3×24B 字段 ＋ `byte@0x48`」（那 0x50 是别的东西的窗口）。改完布局后 `save_game` 落盘字节**冻结后逐字节未变**（布局对了、输出没漂）。
- **证据（布局证据链）**：构造/初始化 `0x3d528c`/`0x3d5291`/`0x3d5296`/`0x3d52a8`/`0x3d52c8`/`0x3d52cc`/`0x3d52d0`/`0x3d52d4`/`0x3d52d8`（`0x3d5260` 为起点、`0x3d4fa0` 为 `Vec` 扩容闭包）；字段落点 `0x3d4ff4`/`0x3d5002`/`0x3d500a`/`0x3d5049`/`0x3d5090`/`0x3d5094`/`0x3d50a3`/`0x3d50a7`/`0x3d510a`/`0x3d5141`/`0x3d5155`/`0x3d51a3`；`save_game`/`load` 侧 `0x3d5658`/`0x3d569a`/`0x3d56aa`/`0x3d5738`/`0x3d5740`/`0x3d62ac`/`0x3d7c80`/`0x3d7c8c`/`0x3d7d5c`/`0x3d8184`；调用/包装 `0x417434`/`0x41c228`/`0x41a4b8`/`0x4a34c4`/`0x4b2864`/`0x4b28b8`。 · 其余指针：`tools/struct_audit.py` `fixtures/game_recorder_layout.tsv` `fixtures/struct_audit4.tsv` `tools/addr_probe.py` `tools/arm64_sym.py`
- **档位**：尺寸/字段序 = `观测`（写回点 ＋ 步长 ＋ `Location`）；`0x38` 是**精确值**（双边界夹逼）；"落盘字节未变"= `逐位`（冻结前后逐字节比）。
- **遗留**：`0x50` 那个窗口**归属仍未知**（只知道不是本结构体）；arm64 侧符号由 `tools/arm64_sym.py` 交叉。

## 134. 度量分母总清算：**527 / 885 / 13,263 是三个不同的东西** ＋ 13,263 条**全量**分类（real-missing 542 / na 9,104 / unknown 3,208）＋ 同源 Android 构建的**真名普查**（游戏本 crate 只 **1,244** 条）⇒ **真正还差 ≈ 555 个函数**

- **结论**：**`527` / `885` / `13,263` 是三个不同的分母**（不可混用）。13,263 条**全量分类** = real-missing **542** / na **9,104** / unknown **3,208**；同源 Android 构建的真名普查显示**游戏本 crate 只 1,244 条函数** ⇒ **真正还差 ≈ 555 个函数（区间 500–600）**，不是 53/65（那只看了 527 内部）。
- **证据（分类用到的锚与表）**：`fixtures/global_triage.tsv`（全量分类）、`fixtures/global_triage_modules.tsv`、`fixtures/global_triage_sampling.tsv`（抽样口径）、`fixtures/global_triage_android_census.tsv`（真名普查）、`fixtures/hybrid_names.tsv`；落码变化点 `0x4f44c0`/`0x4f4a60`（已落码但台账仍报 real-missing）、`0x88bf80`、`0x3c2bc0`、`0x4bbcc0`；预注册 `fixtures/global_triage_plan.txt`。 · 其余指针：`tools/global_triage.py` `tools/function_coverage.py` `tools/f3_triage.py` `tools/propagate.py` `tools/docsec.py` `tools/check_doc_refs.py` `fixtures/function_coverage.tsv` `fixtures/f3_triage.tsv`
- **档位**：三个分母的定义与分类计数 = `观测`（可复算）；**"还差 ≈ 555" = `推断`（区间 500–600）** —— 它依赖"Android 真名普查能代表 Linux 侧"这个假设…
- **遗留**：real-missing 里有已落码但仍计入的行（台账未刷，2 条已知）；`na 9,104` 里混着同体多实例（= 判不了的来源），要在下一轮把"可区分实例"的证据轴补上。

## 135. 复核上一节报的三处"源码层差异"：**① 证伪（原版也画那根光标）**、**② 真差异已修（根因 = 我方自造的"静默也算握手完成"兜底）**、**③ 改判（不是揭示相位差，是我方多画了一条原版没有的弹道）**

- **结论**：三处"源码层差异"逐条复核：**一条被证伪、一条是真差异并已修好、一条改判**。① 「我方回放屏多画一根 270 px 闪烁光标」**证伪 —— 没有多画**：原版回放屏有**同一根**光标（同 3 列 × 90 行、同 `(255,255,255)`、同 1.0 s 周期）；② 握手差异是**我方自造的"静默也算握手完成"兜底**，已删；③ 不是"揭示相位差"，是**我方多画了一条原版没有的弹道**。
- **证据**：停帧/光标判据锚 `0x519530`；握手侧 `0x456df0`；弹道侧 `0x9bbd08`；结果表 `fixtures/client_pixel_fix_results.tsv`；预注册/阈值 `fixtures/frame_capture_freeze_plan.txt`、`fixtures/frame_diff_thresholds.txt`、`fixtures/play_screen_final_targets.txt`。 · 其余指针：`tools/frame_capture.py` `tools/frame_diff.py` `tools/join_handshake_probe.gd` `tools/match_serve.py`
- **档位**：① 证伪 = `观测`（真帧逐像素，两侧同一根光标可量）；② 修复 = `观测`（探针 `tools/join_handshake_probe.gd` 实测握手路径）；③ 改判 = `观测`（弹道 px 归属）。
- **遗留**：弹窗触发时机那条未闭合 —— 何时弹"断线提示"要看 `App` 的 `closed` 分支，**登记为遗留**；`drive_frame` 谁在调（上一节遗留 1a）在 §137 已被答到（播放屏每帧调）。

## 136. 跨构建符号映射：用同源 **Android 2.0.60 arm64** 未剥离的 `.symtab` 给 **Linux x86-64** 定名 —— 179 条无名里 **52 条定到真名（观测档）**、**21 条判成标准库单态化**、**106 条判不了（写清缺什么）**；348 条真名独立核对 **0 冲突**；函数级复原率三口径 **A 279→309 / B 279→309 · 52.9→58.6 % / 63.6→70.4 %**

- **结论**：同源 Android 的未剥离符号表把「**179 条无名里能可靠定名的部分**」一次性钉死：**52 条定到真名（`观测` 档）**、**21 条判成标准库单态化**、**106 条判不了**（逐条写清缺什么）。348 条真名**独立核对 0 冲突**；但夹具内**同一地址多名 37 处** = **24 父子同址 ＋ 13 条真冲突**（Android 侧逐条裁决）。函数级复原率三口径 **A `279→309` / B `279→309`（`52.9→58.6 %` / `63.6→70.4 %`）**。
- **证据（映射与冲突的锚）**：真名来源 `fixtures/naming_android.tsv`（预注册 `fixtures/naming_android_plan.txt`、核验 `fixtures/naming_android_verify.tsv`）；`fixtures/name_to_addr_v2.tsv`（三向：Windows COFF ＋ Android arm64 `.symtab` × 本 Linux 二进制，落地键 `(file,line,col)`）；序列对齐 `fixtures/seq_align_conv93.tsv`；无名归因 `fixtures/unnamed_attrib.tsv`。已定名代表：`0x3a2e10`、`0x3e2830`、`0x4ed670`、`0x446c4c`、`0x4500c0`、`0x499740`、`0x3ee190`、`0x46f690`、`0x45b020`、`0x519d80`、`0x3d4fa0`、`0x465870`/`0x465780`、`0x4782f0`/`0x4783f0`；gdext 产物族 `0x3aae60`/`0x3b6e00`/`0x3b6ed0`/`0x3b7020`/`0x3b70b0`。**地址口径 = ELF vaddr**（Ghidra/REA 要 `+0x100000`）。 · 其余指针：`tools/naming_android.py` `fixtures/naming_android.tsv` `tools/arm64_sym.py` `tools/function_coverage.py` `tools/boundary_audit.py` `tools/coverage_matrix.py` `tools/merge_check.py` `tools/docsec.py` `tools/check_doc_refs.py` `fixtures/function_coverage.tsv` `fixtures/f3_triage.tsv`
- **档位**：52 条定名 = `观测`（符号串 ＋ 序列对齐双证）；21 条 std 单态化 = `观测`；**106 条判不了 = `未知`** —— 缺的证据同一句话：**能区分 `<h…hash…>` 实例的证据**（两份构建的实例化/内联份数不同）…
- **遗留**：13 条同址真冲突已在 Android 侧逐条裁决，但**同一地址多名的根因**（父子同址 24 处）要在命名台账层统一收口；下一步应把"可区分实例"的证据轴做出来。
- **否证/不可判**：V3 类「Android 侧无同名函数」**32 条** —— 属跨构建内联/裁剪差异，**既不能证实也不能证伪**，如实登记（不硬凑定名）。

## 137. Rust 侧弹道时钟：**「多画的那条弹道」= 我方自己那条永远不退场的曲线**（不是旧函数、不是重画）；`active_tick` 改成服务端真值 **615**、`FunctionManager` 活跃窗口语义落码（**揭示 `len/30` ＋ 淡出 60 tick**）⇒ `match_play` **5 798 px → 1 740 px（0.2604 % → 0.0782 %）**

- **结论**：多画的那条弹道**就是我方自己那条永远不退场的曲线**（不是旧函数、不是重画）。落码三件：`active_tick` 改成服务端真值 **615**；`FunctionManager` 的**活跃窗口语义**（**揭露窗口 = `len/30` tick ＋ 淡出 `60` tick**，`len` = 点序列长度；淡出 `alpha = max(0, 1 − (d − len…))`）；播放屏**每帧调 `GraphwarPlane::drive_frame(delta)`**（联机路径）。⇒ `match_play` **5 798 px → 1 740 px（0.2604 % → 0.0782 %）**。
- **证据（时钟与窗口的指令）**：活跃窗口 `0x3be5f6`（`active_tick < tick && 30…`）/`0x3be5fb`/`0x3be5e6`/`0x3be60b`/`0x3be5fd`/`0x3be613`/`0x3be540`/`0x3bf620`；`FunctionManager` 写点 `0x456b80`/`0x456cd3`/`0x456ce1`/`0x456df0`/`0x456f80`/`0x455a40`/`0x455b15`/`0x455b24`/`0x455b2e`/`0x455b36`/`0x455b42`（`0x88888889` 是除 30 的魔数、`0x19fab0`/`0x19f570` 常量槽），槽 `0x3d3530`；曲线揭示 `0x4b67a0`（`min(len, true_len)`）/`0x4b6317`/`0x4b631a`/`0x4b6410`/`0x4b6418`/`0x4b69ec`/`0x4b69f1`/`0x4b69f5`/`0x4b69f7`/`0x4b69fe`/`0x4b6a04`/`0x4b6a0e`/`0x4b2dc3`/`0x4b2e10`/`0x498b70`/`0x498c70`/`0x4992b0`；客户端时钟 `0x515dc0`/`0x516fd0`/`0x518400`/`0x518240`/`0x519840`/槽 `0x9bc468`/`0x9baf38`/`0x9bbd08`。 · 其余指针：`tools/frame_capture.py` `tools/frame_diff.py` `fixtures/rust_trajectory_results.tsv` `fixtures/frame_diff_thresholds.txt` `fixtures/frame_capture_freeze_plan.txt` `fixtures/frame_match_events.txt` `tools/addr_probe.py` `tools/t88_probe.gd` `tools/t88_active_window_probe.gd` `fixtures/t88_active_window_probe.gd`
- **档位**：`active_tick` = 615 与窗口语义 = `观测`（指令 ＋ 探针 `tools/t88_probe.gd`/`tools/t88_active_window_probe.gd`）；淡出公式 = `观测`（波形可测）…
- **遗留**：为什么淡出正好 60 tick 没有指令级来源（只能给现象）；`0x9bbd08` 那条"我方多画的弹道"的完整因果链只到"永不退场"这一层。
- **遗留**：本节其余未定项仍标 `未知`/`推断`，缺什么逐条见上述台账。
- **否证**：三处**被推翻的既有断言** —— ①顺带证伪两条「看起来像」的解释（原节 136.1.3）；②「`FunctionManager` 里仍活跃的旧函数」**不成立**：那一发之前没有任何 `FunctionPoints` 事件（`fixtures/frame_match_events.txt` [phase2] 只发一条），管理器里最多一格，改后同帧 `function_count()==1`。

## 138. 命名台账收口：同址多名裁决（**一个地址只有一条 `outer` 身份**）＋ 5 条 `na:gdext-glue` 与 Android 定名**打架定案** ＋ 7 条 `na:std-mono` 诊断**采纳 6 驳回 1** ＋ 52/47/400 三数对齐 —— 三口径 A `58.6→59.2 %` / B `70.4→**71.2 %**`（招牌）/ B′ `69.3→70.1 %`

- **结论**：命名台账收口四件事：① **同址多名裁决** —— 定「**一个地址只有一条 `outer` 身份**」；② 5 条 `na:gdext-glue` 与 Android 定名**打架 → 定案**；③ 7 条 `na:std-mono` 诊断**采纳 6、驳回 1**；④ **52 / 47 / 400 三数对齐** —— **`400` 从来没写错，是工具没跟上**（`348 + 52 = 400` 一直成立）。三口径 A `58.6→59.2 %`、**B `70.4→71.2 %`（招牌）**、B′ `69.3→70.1 %`。
- **证据（同址多名与冲突裁决的锚）**：`0x523410`/`0x438880`/`0x48dccc`/`0x4500c0`/`0x499740`/`0x46f690`/`0x3ee190`/`0x3d4fa0`/`0x465870`/`0x4782f0`/`0x3a2e10`/`0x3e2830`/`0x45b020`/`0x519d80`；gdext 族 `0x3aae60`/`0x3b6e00`/`0x3b6ed0`/`0x3b7020`/`0x3b70b0`/`0x3b6c70`/`0x3bfdd0`/`0x3caa20`/`0x522070`/`0x5238c0`；同名/同址族 `0x4b4130`/`0x4b5df0`/`0x514a10`/`0x516ad0`/`0x4d1ca0`/`0x4d1d50`/`0x4d1e00`/`0x4d1e60`/`0x4d2550`/`0x4d88b0`/`0x4d95f0`/`0x4d96e0`/`0x3a54e0`/`0x3a55e0`/`0x3a5620`/`0x465780`/`0x4783f0`；`0x438880` 族（`0x438896`/`0x43889e`/`0x4388a0`/`0x4388a6`/`0x9bafd0`/`0x8f40a0`/`0x58272a`）；`0x4c6b40`/`0x4c6c50`/`0x4cac88`/`0x9ba888`。 · 其余指针：`tools/three_way_match.py` `tools/naming_android.py` `tools/f3_triage.py` `tools/function_coverage.py` `tools/boundary_audit.py` `tools/coverage_matrix.py` `tools/merge_check.py` `tools/docsec.py` `tools/check_doc_refs.py` `fixtures/naming_android.tsv` `fixtures/naming_android_verify.tsv` `fixtures/name_to_addr.tsv` `fixtures/name_to_addr_v2.tsv` `fixtures/unnamed_attrib.tsv` `fixtures/f3_triage.tsv` `fixtures/function_coverage.tsv` `fixtures/boundary_audit.tsv`
- **档位**：四项收口 = `观测`（每条裁决可复算到符号/指令）；三口径读数 = `观测`（生成物）；**"一个地址只有一条 `outer` 身份"是判据（知识）不是读数** —— 后续台账必须照它写。
- **遗留**：驳回的那 1 条 `na:std-mono` 仍按原档挂着；同址同名余项由命名台账统一管，**不要再各写一份**。

## 139. `graphwar_module_container.rs`：49 条「全仓最大代理缺口」= **48 条单态化副本 ＋ 1 条 drop glue**，源码级缺口 **0**

- **结论**：`graphwar_module_container.rs` 的 **49 条「全仓最大代理缺口」**逐条判决 = **48 条单态化副本 ＋ 1 条 drop glue** ⇒ **源码级缺口 = 0**（这 49 条不是待写函数，是编译产物）。
- **证据（分组的锚）**：`0x527e80`/`0x443bc0`/`0x465068`/`0x47e490`/`0x3eba44`/`0x4694f0`/`0x46a490`/`0x46c5a0`/`0x46ee00`/`0x46f014`/`0x46f020`/`0x49e520`/`0x858aa8`/`0x197000`/`0x409c70`/`0x483574`/`0x407848`/`0x407b9c`/`0x40a01c`/`0x40a028`/`0x40a070`/`0x40a07c`/`0x40a5dc`/`0x40a5e8`/`0x49f260`/`0x49f18c`/`0x49ef10`/`0x49e368`/`0x4a52f4`/`0x46a3f0`/`0x46c430`/`0x4b2350`；魔数 `0x52dc00116fd8`；模块容器自身族 `0x517690`/`0x4500c0`/`0x515590`/`0x5159a0`。**地址口径 = ELF vaddr**（Ghidra/REA 要 `+0x100000`）。 · 其余指针：`fixtures/gap_modcontainer.tsv` `fixtures/gap_modcontainer_plan.txt` `tools/global_triage.py` `fixtures/global_triage.tsv` `fixtures/global_triage_modules.tsv` `tools/function_coverage.py` `tools/addr_probe.py` `tools/loc_xrefs.py` `fixtures/naming_android.tsv` `fixtures/f3_triage.tsv` `fixtures/function_coverage.tsv` `fixtures/naming_android*`
- **档位**：48 条单态化 ＋ 1 条 drop glue 的归类 = `观测`（形态 ＋ 闸门未触发）；「源码级缺口 0」= `观测`（前提是那 25 型并集闭合，逐条在 `fixtures/gap_modcontainer.tsv`）。
- **判据（预注册 C5 证伪闸）**：块内序号若**不一一对应 / 块有洞 / 某条 `M` 不在 25 型里 / 某条 L 键与本组不同** ⇒ **不许判 `na`** —— 实测**一条都没触发**：四组内部 `size` 完全同值、块等距无洞、类型并集闭合。
- **遗留**：这块的 `na` 归类要回写全局台账（跨任务）；下一块"最大缺口"应按同法先跑预注册闸，别再逐个函数读。

## 140. `graphwar_game_state_manager`：「52 条缺口」是机器码条数，不是工作量 —— 四个口径分开算（52 / 38 / 31 / 33），真缺 12 条源码函数

- **结论**：M（机器码条数）= **52** = 44 具名 + 7 `core::ptr::drop_in_place` + 1 serde `__FieldVisitor`；S（合并多副副本后的源码函数）= **38**；1:1（一副机器码 ↔ 一个 Linux 地址 ↔ 一个 `outer` 名）= **31**；G（`boundary_audit.tsv` 里 `ours_file` = 本模块的行）= **33**（32 个不同方法名）。⇒ 真缺 = `real-missing` 10（9 条独立 FDE + 1 条泛型闭包）+ `real-missing(inlined)` 2 = **12 条**。**不许拿 `52−17=35` 当工作量**（`gap_proxy` 只用于排序）。
- **口径差额（可逐条复算）**：7 副 48 字节等价副本 `subscribe_to_events_event_handler::{{closure}}`（`0x4add1c`/`0x4add4c`/`0x4add7c`/`0x4addac`/`0x4adddc`/`0x4ade0c`/`0x4ade3c`）合并成 1 条；2 条 serde derive（`0x4a52f4` `serialize` / `0x4a53e8` `deserialize`）判 `na:other`；`request_update_function` 在 Linux 侧**有 2 个地址**（`0x475f50` F1 已实现 + `0x3caa20` 是其体内 `Vec::retain` 的单态化，判 `na:std-mono`，证据 `0x475514 call 0x3caa20`，实参 `&mut self+0x48` + 闭包三元组）；Android 独有 4 条（`start_game`/`set_turn_count`/`report_fired_function`/闭包副本）。
- **证据**：`fixtures/gap_gamestate.tsv`（38 行 × 15 列，三轴列 `L_axis`/`F_axis`/`S_axis`）· `fixtures/gap_gamestate_plan.txt`（判据**先写死再跑**）· `tools/global_triage.py --android-census | grep game_module` · `tools/arm64_sym.py mod graphwar_game_state_manager` · `tools/function_coverage.py --stats` · `tools/boundary_audit.py --check`
- **档位**：逐位（闭包 7 副 size 全等 48；`0x475514` 的 call 实参；落码 6 条的立即数/tag）+ 观测（`.symtab` 分类、L/S 轴）
- **判据（三轴 + 四条正对照，跑前预注册）**：L 轴 = `panic::Location` 的 `(file,line)` 键集，Android 侧必须解 `.rela.dyn` 的 `R_AARCH64_RELATIVE` 还原 `file_ptr`（文件里那 8 字节是 0）+ `adrp/add` 取址 ⇒ **32/33 行键集完全相同**；S 轴 = `min(size_a,size_l)/max(...)` = **0.61–0.99**，闸 `0.6`；**F 轴（`.rodata` 小立即数 Jaccard）0.11–0.44 无判别力 ⇒ 只登记、不参与判决**。正对照：C1 已实现 17 条 17/17 找到同名 · C2 0 条孤儿 · C3 尺寸比中位数 0.94 且无 <0.4 · C4 闭包 7/7 全 48B。
- **落码 6 条（逐位）**：`set_lock` `0x477fa0`（`0x477fa5 mov %sil,0x11e`；`0x477fcb` 立即数 ⇒ tag 69 `LockInfo`）· `set_name` `0x478010`（tag 29 `GameNameInfo`）· `request_axis_mode_change` `0x4764b0` / `request_time_mode_change` `0x4765f0` / `request_function_mode_change` `0x477410`（三者都 `0x46e140` 取 `GraphwarModeManager`，读 `[rbx+0x30]/[rbx+0x31]/[rbx+0x32]`，变体数 4/6/2 与 tag 45/48/46 四路独立对上 ⇒ **改模式 = 本地先改再广播**，不是等回包）· `handle_chat_message` `0x473d00`。
- **两个字段结案（基址先钉死）**：`Gd` 句柄对象布局 = `{rc@0x0, ?@0x8, borrow@0x10, 实例数据@0x18}`（通用形态 `0x477fb3 cmpq $0x0,0x10(%rbx)` + `0x477fc2 lea rdi,[rbx+0x18]`）⇒ **数据偏移 = 对象偏移 − `0x18`**。数据 **`+0x11e`（对象 `+0x136`）= 房间锁位**，全 `.text` 写点唯一 `0x477fa5`（另有对象口径 `0x3e29c5`/`0x4520a7`）⇒ 「锁只能经 `set_lock` 改」是结论；数据 **`+0x11f`（对象 `+0x137`）= 结局字节**（`start_game` `0x46f761 movb $0x3` = 未定；`set_state` `0x47822f–0x478236` 写 `2−(x&1)∈{1,2}`；`queue_end_turn_trigger` 闭包 `0x475c14`；`check_save_level` 读它，非 0 就不写战役存档）。
- **`0x46be70` 结案**：= `ModuleContainer::get::<GraphwarGameStateManager>()`，**就是本类自己**（`docs/02` §22.3 的 `get` 列，size 296 = `0x128` > `0x11f`）⇒ `+0x137` 不是别的 manager 的位。**否证 §113.6 把它记成「推断」档**（升为逐位）与 **§123.3.1「`+0x137` 是哪个 manager 的哪一位」之问**。以后问「`+0x1xx` 是哪一位」，先查 `docs/02` §22.3 的 `size` 列 + 对象基址 `+0x18`。
- **新行为（逐位）**：`handle_chat_message` 里 `-skip` 是**「全员同意就开局」指令**：文本正好 5 字节 `0x696b732d`、自己投一票、玩家表全员都投过、状态 = `WaitingForFunctions`、局名**不以 `Level`（`0x6576654c`）开头** ⇒ 尾跳 `setup_and_start_game`。**否证 `docs/161` §2.4「体内 0 条 `add_event`（纯转发给订阅者）」**：转发那一段确实是订阅者循环，但体内还有这条业务指令。
- **P2 假抬陷阱（本节踩过，必须记住）**：源码注释里写一个裸地址 `0x474490`（`setup_and_start_game`），`tools/function_coverage.py` 的 P2 地址指认就把它抬成 **F1** —— 而它**并没有被实现**。⇒ **注释里引一个地址 ≠ 实现了它；P2 是机制证据，不是语义证据**（`ADDR_MANUAL` 就是为这个建的）。vaddr 只留在 `fixtures/gap_gamestate.tsv`。
- **偏离登记**：D1 F 轴降级（预注册四样只做了小立即数 Jaccard）⇒ 判决靠 L+S+名字，**不冒充三轴齐备**；D2 任务书「13 条确证 + 3 条判不了」实为「13 条有真名 / 3 条 `hyb:*` 只有预测名」，按指令判 ⇒ 16 条里 **`real-missing` 15 · `na:std-mono` 1**，以本节为准。
- **未知 / 待证**：`-skip` 语义只到「尾跳 `setup_and_start_game`」，本体未落码 ⇒ **不能写"跳过这一回合"**（那是猜测）。还剩 6 条（`set_player_num_soldiers`/`request_fire_function` 只差一张表的语义：`0x3bf230` 过滤条件、`self+0x48` 写入点），逐条缺什么见 `fixtures/gap_gamestate.tsv` 的 `missing_what` 列。

## 141. 命名/台账收口：v1 不再做同址裁决（B 区跨表冲突 31 → 0）+ `na` 判据补「调用形态」闸（全量重扫 89 条，**0 条改判**）

- **结论 ①（跨表冲突清零）**：`fixtures/naming_android_verify.tsv` 的 B 区「夹具内同址多名」**31 → 0 条**，其中**真冲突 4 → 0**（`0x4500c0` / `0x3e2830` / `0x465780` / `0x4783f0` 全部消失）。改法：`load_targets()` 里 v1（`fixtures/name_to_addr.tsv`）**只在 v2 没有 `role=outer` 身份的地址上**才并进 `allnames`（v2 落地 312 个 @527、v1 落地 319 个 ⇒ v1 仍为 19 个 v2 未落地的地址服务，v1 自身冲突照样查得出）。
- **正/负对照（负结论必须先证明判据活着）**：`naming_android.py verify --self-check` 负对照「真实夹具 B 区 = 0 条」；正对照各注入一条假名字 —— (a) **v1-only** 地址 `0x472400`、(b) **v2 已落地**地址 `0x3a2e10`，**两者都被同一条判据抓到**（各报 1 条）⇒ 「0 条」是判据活着下的 0 条。
- **副作用**：A 区逐条判定一个数没变（V1 256 / V3 31 / V4 43 / V5 1，冲突 0）；`fixtures/boundary_audit.tsv` 与 `fixtures/function_coverage.tsv` 重跑**逐字节不变**。
- **结论 ②（`na` 判据补两道闸，判据方向没放宽）**：**E6 `R-CALLFORM`（硬闸，只对 `na:std-mono`）** = 必须满足「**体本身就是泛型算法**」的形态证据，二者取一：`CALLERS(rel32) ≥ 1` **或** R-STD 结构组 A/B/C 命中；两条都不满足 ⇒ **不许** `na:std-mono`。**E7 `R-WRAP`（复核闸）** = Android 侧命中 **wrapper 家族**符号 **且** Linux 函数自身 `Location` 含 `src/graphwar_*.rs` ⇒ 游戏闭包被内联进 foreign wrapper ⇒ **不许 `na:*`**。
- **闸有效吗**：正对照 `0x438880`（T89 的驳回项）**E6 拒**（`CALLERS=0` 且 A/B/C 全不中）**+ E7 拒**（`__rust_begin_short_backtrace` + 游戏 Location）**双拒**；负对照预注册 12 条 std 全过闸（10 `direct` + 2 `indirect` 靠 R-STD B/C）+ 18 条台账 `na:std-mono` 全过。
- **结论 ③（全量重扫 89 条 `na:*`：0 条改判）**：`direct` 25 / `indirect` 26 / `handed-out` 38 / `dead` 0，**改判 0、复核触发 0**；有 Android 符号轴的 20 条里 18 条命中 `core::slice::sort`/`quicksort`/`Vec::retain`/`from_iter`/`Rc::new_cyclic_in`/`LocalKey::with` 这些**泛型算法本体**，2 条命中 gdext `handle_fallible_call` 但 Linux Location **全在非游戏文件** ⇒ wrapper 本体。**为什么必然是 0 条**：那个失败模式**只可能从 Android 轴（R3 负向推断）进来**，`tools/f3_triage.py` 的机器规则对 A/B/C 全不中的行本来就判 `real-missing`，**从来不会**给出 `na:std-mono`。
- **⚠️ 这 0 条改判的价值 = 把 T89 的教训变成可复跑的闸**，不是「又修好几条」：没有让复原率上升 0.1 pp，也没新增 F1。
- **落地勘误 E11（控制组当场抓出）**：第一版把 `indirect` 当第三腿（`CALLERS≥1 ∨ INDIRECT≥1 ∨ R-STD`）—— **F 组正对照证伪**：`0x438880` 同样是 `indirect`（槽 `0x9bb940` 被 std 线程入口 `0x43b070` 用 `call qword ptr [rip+0x580839]` @`0x43b101` 调用）⇒「被间接调用」对**合法单态化**与**被交出去的游戏闭包同时成立**，**零区分力**。最终判据回到 E6 原文，`indirect` 降为**诊断列**。
- **落地勘误 E12**：台账 `name` 列必须取 `fixtures/boundary_audit.tsv` 的名字 —— 改「重跑生成」后第一次跑，`tools/function_coverage.py` 的 M7 闸报 **5 条假违例**（`function_coverage.tsv` 的符号名带 `::{{closure}}`，boundary 的 v2 `role=outer` 名不带：`0x4c5c00`/`0x4c5cb0`/`0x4c5d60`/`0x5153f0`/`0x520100`）⇒ 显式取 boundary 名后 **rc=0**。
- **控制组与幂等**：`f3_triage --control` 改前是**红的**（rc=1，3 条 ✗，全在 B 组的 3 条 G4 源码闭包），按 §10 E9 修期望值 + 补一条**活着**的 G4 正对照（`0x4eb94b`，Location `src/math_function.rs:184:24` 被 ≥2 条无名 F3 行共享，必须仍判 `unknown`）⇒ **rc=0、0 条 ✗**。台账重跑**不再冲掉裁决**：主表 154 → 143 行，共享的 143 行类别 0 条变化，11 行（8 `real-missing` + 3 `unknown`）以 `# [归档]` 注释行保留（不参与机读计数），重复重跑 MD5 不变。
- **把 T89 的 6 条裁决搬进 `MANUAL` 是硬前置**：不搬则 `f3_triage --stats` 的三口径是 `70.7 / 69.6`（`na` 总数只有 84，比台账少 5 条；另有 1 条 `0x523410` 被机器错判成 `na:gdext-glue`）；搬后回到 **`71.5 / 70.3`，与招牌数一致**。另 5 条 §138.3 的裁决**不进 MANUAL**（已被 T87 定名抬进 F1/F2、不在 F3 集合，写进去也没有效果，代码里留了可复跑的理由）。
- **三口径一位未变**：A `313/527 = 59.4 %` · B `313/438 = 71.5 %`（招牌）· B′ `313/445 = 70.3 %`；`na:*` 89 条 / 强 na 82 条不变。
- **证据/复跑**：`tools/naming_android.py`（含 `verify --self-check`）· `fixtures/naming_android_verify.tsv` · `fixtures/f3_triage_plan.txt` §10 勘误（**追加式**，§1–§9 一个字未改）· `tools/f3_triage.py`（`--control` / `--stats`）· `fixtures/f3_triage_na_rescan.tsv` · `tools/function_coverage.py`

## 142. 四个小模块 16 条 F3 的裁决：13 条 `real-missing` 全部落码 / 3 条 `na:std-mono` / 0 条 `unknown`

- **结论**：16 条 = **13 `real-missing`（12 个源码函数 + 1 个闭包体 ⇒ 13 条机器码进 F1）+ 3 `na:std-mono` + 0 `unknown`**；四模块 F3 **16 → 3**（剩 2 条是已裁决的 `na:std-mono`，另 1 条 `0x3bfdd0`）。最大一条 **`0x3db3e0`（4240 B，T62 记为「未落」）攻下来了**。
- **判据（逐字继承，阈值一字未改）**：五类定义 + `R-STD`/`R-GDEXT`/`R-OTHER`/`R-REAL`/`R-UNKNOWN` 优先级 E1–E4 见 `fixtures/f3_triage_plan.txt`；体积闸 `VOL_CAP`：`na:*` 要求 FDE ≤ **0x800**（`0x3db3e0` = `0x108e` ⇒ 天然不可能 na）；**调用形态闸**三形态 —— `rel32≥1 & slot=0` = 直接被调（必要形态，**但单靠它不能定案**）· `rel32=0 & slot≥1` = 地址只在数据槽（**禁止据此判 `na:std-mono`**，T89 驳回 `0x438880` 的教训）· `rel32=0 & slot=0` ⇒ **必须另找间接链，否则判 `unknown` 并写明缺哪条链**；`na:std-mono` 必须 Android `.symtab` **正向指名** std/alloc 泛型本体。
- **证据**：`fixtures/gap_f3misc.tsv`（16 条逐行依据）· `fixtures/gap_f3misc_plan.txt`（判据先写完提交才反汇编）· `.reference/steam/android-2.0.60/libgraphwarrust.so` 的 `.symtab` · `tools/function_coverage.py --stats` · `tools/coverage_matrix.py --check`
- **档位**：观测（arm64 真名 + 语义）+ 逐位（`0x3db3e0` 的三段同形与三跳身份）。⚠️ 13 条落码**全是观测档**：注释能指到指令、单测期望值取自立即数/表项，但**没有**与真二进制逐字节对拍 ⇒ 逐位复核仍是欠账。
- **否证 ①：T62「`0x3db3e0` 是三层嵌套循环」不成立** —— 体内是**三段同形的顺序块**（皮肤/脸/帽子，每块 = 一次 hash 查找 + 一次取贴图 + 一次 `set_texture`），「三层嵌套」是同一段代码展开三遍的错觉。
- **否证 ②：T62 的另一处卡点 `[rax+0x418]` 不是游戏业务代码** —— arm64 同位是 `BindingStorage::ensure_main_thread`（`0x7f0ebc`）→ `[x8+0xd10]` → `ldarb [x8+0x14f0]` → `blr [x8+0x418]` = gdext 引擎接口表的一格（`RefCounted::unreference` 的 ptrcall）⇒ 不构成缺口。
- **`0x3db3e0` 的三跳身份（arm64 真名，观测）**：`GraphwarNodes::get_node_by_name_rec` `0x3a51a8`（×4）· `GraphwarModuleContainer::get_module::<GraphwarTextureLoader>` `0x49fb84` · `CanvasItem::set_visible` `0x7e68e0` · `GraphwarTextureLoader::get_skin_texture` `0x40c1cc` / `get_face_texture` `0x40c0a4` / `get_hat_texture` `0x40bf7c` · `Object::call` `0x36bdf4` + 串 `"set_texture"`（`0x19bec0`，len 11）。
- **`0x3db3e0` 语义**：`add_player_victory_icon(graphics_id, index)` = 取节点 `"VictoryPlayerContainer{index}"`（22 字节前缀 `0x19bf62` + `<u32>::_fmt` 十进制），把该 `graphics_id` 的**皮肤 / 脸 / 帽子**三张贴图按 `SkinIcon`(`0x179470`) → `FaceIcon`(`0x1791f0`) → `HatIcon`(`0x19bf78`) 刷上去并 `set_visible(…, true)`；某类贴图在缓存表 `+0x48`/`+0x78`/`+0xa8` 查不到就整块跳过。失败臂串 `"Upcast failed. This is a bug; please report it."`（`0x19be91`）。
- **两条 `unknown` 闭包行同源**：`0x5153f0` / `0x520100` 是**同一个闭包的 `call_mut` + `call_once`**；形态 = 订阅闭包的 `call_mut` 里把这个方法体内联了一份，**独立本体没被直接调用，原因未知**（如实记、不编）。
- **落码 13 条（vaddr → `src/`）**：`inject_events` `0x3d61a0` · `go_to_first_checkpoint` `0x3d6a40` · `go_to_next_checkpoint` `0x3d68b0` · `go_to_previous_checkpoint` `0x3d6bb0`（`src/graphwar_replay_player.rs`）· `effect_info_event` `0x4bf090` · `game_state_event` `0x4bef20`（`src/graphwar_audio_control.rs`）· `resubscribe_to_events` `0x514d80` · `subscribe_to_event_with_id` `0x515320`（**hyb 预测地址 = 推断**，且该函数本身不在 527 里）· `start_client_to_replay` `0x514f20`（`src/graphwar_backend.rs`）· `add_player_victory_icon` `0x3db3e0`（`src/graphwar_play_screen_control.rs`）。
- **否证 ③（方法论）**：预注册说「音频两条的调用链靠 `new` 里 4 个 `dyn FnMut` vtable 的 `call_mut` 项解出来」——方向对、**地址错**：模块文档记的 vtable 地址（`0x85b0f8`/`0x85b120`/`0x85b148`/`0x85b170`）在 `.rela.dyn` 里**没有任何重定位**（全 0），照它们读出的 `call_mut`（`0x4d5434`/`0x4d5f58`）**不是指令边界**。改用「扫 tag 常量的第二份副本」才定位到真 shim（`0x4d2f70`/`0x4e2d50`）⇒ **`src/graphwar_audio_control.rs` §2 那张 vtable 表已不可引用**（登记在此，未改）。
- **未知 / 陷阱**：`+0x00` 被写成 0（arm64 `0x3d9b00 str xzr,[x20]`）⇒ **「2 由谁写、语义是什么」未知**；指令是硬的（x86/arm64 一致，不是读错），按「只记指令、不编语义」落码。**`fixtures/function_coverage.tsv` 的 `gap` 列不看 na 台账**：`0x5238c0`/`0x522070` 判 `na:std-mono` 后仍被算成 gap（pin 子类还是 `register-only`）⇒ **报「确证缺函数边界」时必须同时看 `na` 列**，否则这两个模块永久显示 1 条假 gap。

## 143. 全局台账刷新（`fixtures/global_triage*.tsv`）：F1+F2 409 → 390、49 行改判 `na:other`，源码级缺口只能给「推断上界 ≈215」

- **结论**：重跑 `fixtures/global_triage_modules.tsv` ⇒ `lin_F1F2` **409 → 390**、`lin_F3` **118 → 137**、`lin_F3_real` **51 → 39**，82 个模块里 **15 行**变化。任务书那「25 条」= **34 条离开 F1/F2**（T85 的 33 + T89 的 1）**− 9 条进入**（T87/T88 的 4 + T89 的 5）；相对 T92 报告时刻再 +6（T94 落码）⇒ 与该报告时刻只差 19。「384」是 **T92 那一刻**的读数（T94 未合并）。
- **证据**：`fixtures/global_triage.tsv` · `fixtures/global_triage_modules.tsv` · `fixtures/global_triage_refresh_diff.tsv` · `fixtures/global_triage_refresh_plan.txt`（预注册，先提交后跑）· `tools/global_triage.py`
- **判据（一个字未改，只换了台账输入）**：五层证据 **L1 `Location` / L2 结构 / L3 串 / L5 布局 / L4 扩散** + `VOL_CAP = 0x721` + 六类定义**全部不动**。唯一的判据增量 = 一张**人工裁决表** `tools/global_triage.py::T93_MANUAL_NA`（49 个地址，运行时与 `fixtures/gap_modcontainer.tsv` 交叉校验）。
- **49 行改判（43 `real-missing` + 6 `unknown` → `na:other`）**：48 `own-generic-mono` + 1 `drop-glue`；`real-missing` **542 → 481**、`unknown` **3208 → 3199**。**为什么现有判据判不了**：这 49 条**一个 `panic::Location` 都没有**（T93 C1 正对照：A/B/D 组 49 条 `locs` 为空）⇒ 进不了按 Location 建的 527，只能落 L5/L4 推断层 ⇒ 旧快照把它们判成 `real-missing/prop:game` —— 正是 T86 §134.7 自己预告过的失败模式。
- **档位**：观测（计数与台账值）· 推断（L4/L5 级联的 19 行**全部**在推断层，改的是「推断的出处」不是事实；这 19 行没有一条在 527 里 ⇒ 527 层结论不受影响）
- **源码级缺口（三个数各是什么，别混）**：`M = 574`（机器码条数）· `S = 397`（减法式）/ `408`（严格集合差）⇒ 去掉宏产物后**候选真源码函数 ≈215**。**555 与 399 都是旧口径**（555 的基准是 409 台账、399 的基准是 294 名字）。**决定：文档里双口径并列**，S 口径**不写成陈述句**，招牌数 `tools/function_coverage.py --stats` 的 **B = 319/438 = 72.8 %** 一处不改；`docs/00`/`README`/`HANDOVER` 不在范围内。
- **为什么 ≈215 只能算推断**：两侧名字来自**两份不同构建**（arm64 2.0.60 与 x86-64 2.0.60），名字集不能逐条对齐——Android 有整体内联掉的函数，Linux 有 Android 没有的闭包副本 / `panic_cold_explicit` / `?::_` 未知名。要收口必须换轴（Location 键 / TypeId 常量 / 装配点调用序），样板是 §139 的 `graphwar_module_container`。
- **三口径（只读复算，一位未变）**：A `319/527 = 60.5 %` · **B `319/438 = 72.8 %`（招牌）** · B′ `319/445 = 71.7 %`。`fixtures/f3_triage.tsv` **一字未改**（它是分母来源）⇒ 这正是「没靠改判据抬招牌」的自证。
- **尚存的已知欠账（逐条）**：① **4 条 527 行的 `L1-t82` 被推断层覆盖**（`0x44e8f0`/`0x44f990` → `na:gdext-glue/region:gdext`；`0x5153f0` → `real-missing/region:game`；`0x520100` → `real-missing/prop:game`）—— 这是「硬证据优先」原则未落实，修它会改判据语义（预注册写明一字不改），登记给下一轮；② `fixtures/f3_triage.tsv` 的 **6 条陈旧行**唯一原因是 T94 在 T92 之后合并（T92 归档清单里没有它们）；③ **引用 T86 的抽样错误率时必须说明「基于 T86 旧分类」**，下一步按新表重抽（费率照 T86 §E3：`real-missing` 10% / `na:*` 2% / `unknown` 1%）并做正/负对照。
- **预注册自己错了一处（已订正并登记）**：plan §5 的 S2 原写「`layer ∈ {L1-location, L1-t82}` ⇒ 必须在 527 里」——**错**：走 registry/std/gdext Location 分支的行 `layer` 也是 `L1-location`（**2,579 条**不在 527）。正确写法 = **以 527 台账为循环对象**（bucket ⇒ 期望类）；判据方向不变，S1/S2/S3 全过（S2：F1/F2 390/390 全 `implemented`，F3 137 里 133 按标签对上、4 条落推断层）。
- **复跑（顺序固定，前两步必须过）**：`$PY tools/global_triage.py --build-index` → `--control`（rc=0 才继续）→ `--no-manual --out <基线>` → 默认跑（含 T93 人工裁决，写 `fixtures/global_triage.tsv`）→ `--android-census` → `--self-check --baseline <基线>` → `--write-diff <旧表>`；三口径用 `python3 tools/function_coverage.py --stats`。

## 144. 客户端流程/时序层迁回 Rust：76 段逐段过账（move 4 / partial 13 / keep 59），只搬了 3 处，另挖出 6 条我方与真值不符

- **结论**：`fixtures/client_flow_ledger.tsv` 把三份仿制品逐段过账 = **76 段**（play_screen 44 / app 16 / session 16）⇒ **move 4 / partial 13 / keep 59**；move 全部落在 **3 处代码改动**上（S06 与 S13 是同一个新出口）。`keep` 占 59/76 的理由见 §144.1。
- **搬了 3 处（观测档，地址即证据）**：① **P15** 联机 `TickRequest` 节奏 → `GraphwarTickHandler::tick`（`0x519840`）+ `handle_connected_to_server_event`（`0x519630`）；② **P39** 联机倒计时 → `TurnClock`（归 `graphwar_play_screen_control`，指令区间 `0x470989`–`0x4709ec`）；③ **S06+S13** 7 条状态同步的名单/顺序（`on_new_connection`，逐字节）与 `NewConnectionRequest` 的版本串（`0x4693c0` 的立即数）。
- **证据**：`fixtures/client_flow_ledger.tsv` · `fixtures/frame_diff_thresholds.txt` / `fixtures/frame_capture_freeze_plan.txt`（两个判据文件**一个字节都没改**，`git diff --exit-code` 自证）
- **档位**：观测（地址/立即数/逐字节名单）；`keep` 的 59 段多为「无证据改不了」而非「已证相同」
- **我方与真值不符的 6 条（本节最值钱的部分）**：① **P15** 节奏：我方判据与真值**不同相**（已改）；② **P39** 联机倒计时是**与 `TurnClock` 平行的第二份时钟**，且 `_turn_clock` 在联机分支**从没被配过**（已改）；③ **S13** 同一批真值散在**三处**（已收敛）；④ **P25** 我方按 `alive` 过滤而真值**不按**（未改，登记）；⑤ **P38** `is_on_turn` 被我方当成「我能开火」（未改，登记；判据换源见 §172）；⑥ **P41** 一条**从 T88 起就不成立的注释**（未改，登记）。
- **未知 / 遗留**：④⑤⑥ 三条语义差异**只登记未落码**；`keep` 里的时序段仍缺「原版 `.gd`/控制器真值」这一手，下一任从这里接（逐条见 `fixtures/client_flow_ledger.tsv` 的 `next_step` 列）。

## 145. `root_node` / `button` 的 gap_proxy 逐条分诊：`button` 的 29 条差**全是 gdext 宏产物**（`real-missing` 0）、`root_node` 唯一真缺口落码

- **结论**：`button`（Android 35 / Linux 6）⇒ **29 条差 = 25 `na:gdext-glue` + 4 `na:other/drop-glue`，`real-missing = 0`**（那 6 条真业务我方早已实现）。`root_node`（45 / 23）⇒ 28 条宏/AST 产物（`na:gdext-glue` 20 + `clap-derive` 1 + drop glue 6 + **`unknown` 1**）+ **17 条真业务**，其中 **1 条真缺口**已落码。⇒ 「gap_proxy 差多少条」不等于「要写几个函数」。
- **判据 / 陷阱**：`gap_proxy = 两个分母相减`，先判性质再判工作量。⚠️ **并列陷阱**：Linux 侧 `graphwar_button.rs` 的 527 行**恰好也是 6 条**，与 Android 的 6 条同数但**不是同一批函数**——同数不等于对应。**体积不是本模块的区分器**（如实写，没拿体积当判据）。
- **唯一落码（观测档）**：`GraphwarRootNode::get_media_storage_path`（Linux `0x3b00d0` / FDE `0x754`）⇒ 527 台账 **F3 → F1**。语义：iOS 走 `globalize_path` 且**不**追加前缀、非 iOS 走系统目录、平台名必须逐字节 `"iOS"`。**三条推断明写在源码 §9 不装结论**：`"/Graphwar"` 与时间戳串的先后（模型取 `base + "/Graphwar" + stamp`）、其余两条见 `src/graphwar_root_node.rs` §9；14 条关键指令的完整表也在那里。
- **证据**：`fixtures/gap_rootnode_button_plan.txt`（预注册，先提交后跑，只许追加 §9 勘误）· `fixtures/boundary_audit.tsv` · `src/graphwar_root_node.rs` §9 · `tools/function_coverage.py`
- **三个悬案结案（T71 §123.3.1 / §123.8 第 4 条）**：① 字段 **`+0xb0` 写点 6 条全找到**（含哨兵写入点 `0x3b2e1d`）；② 字段 **`+0x1f8` 在本模块归属内 0 条写点** ⇒ **闸门语义仍未解**（缺什么已写清）；③ **`GATE_B(+0x1703)` 闭环**（写 3 处 / 读 2 处），正对照 `0x3b50d4 mov byte [rax+0x1703], 0` 被扫到且正确判成「写」而非「读」。
- **`unknown` 的判法（闸门示例）**：`Args as clap_builder::derive::Args::augment_args`（**5752 B > `0x800`**）⇒ 预注册 §2.4 硬闸**不许**判 `na:*`，保守落 `unknown`（plan §9 勘误 E1）。
- **分母外 3 条 `real-missing` 未落码 + 缺什么**：`0x3ab19c` `print_help_and_exit_if_requested`（288 B，`rel32=2`，与 `user_args` 成对、都在 `init` 里被调）—— 缺 `Args` 结构的字段表：它消费的是 `clap` 解析结果，字段集合只能从 5752 B 的 `augment_args` derive 展开里读，**没读完就不写**。

## 146. 弹道终场与断线提示两处收口：原版**没有**「到点即清」，断线提示在 `GraphwarRootNode::process` 里；「我方没弹」被证伪

- **结论 ①（弹道退场）**：原版**没有**「弹道到点就清线」这个动作。线只有**一条**退场路径 —— `GraphwarPlane::draw` 尾部循环里「出了活跃窗口 ⇒ `FunctionDrawer::remove_function`」（`0x4b6418` → `0x498b70`，只 `queue_free` + 删抽屉的表）；窗口 = 揭示 `len/30` tick **+ 60 tick 淡出**，淡出 `alpha = max(0, 1 − (d − len/30)/60)`。
- **证据 ①（逐位，两处独立给出同一个 60）**：`0x3be60b` 的 `$0x708` = 1800 · `0x455b2e` 的 `−60.0` · `0x455a40` 全函数（T88 §137.3 已翻，本节复核）
- **我方错在哪（观测）**：只在客户端一处 —— `_on_shot_arrived()` 一到「落地」就 `_clear_curve()`（= `clear_function_points()` + 对每个 drawer `remove_function()`）⇒ **淡出段整段被砍掉**；Rust 侧（`function_fade_on_tick` / `is_active_function` / `feed_functions` 的 `update_function_fade`）T88 已经做对了。
- **改法**：**联机路径不再清线**，退场交给平面自己按 tick 轴走；**回放 / 本地局保留清线**（这两条各自的时钟到「揭完」就夹住不再走 ⇒ 不清就永远不退场，§137.6 第 4/5 条）。
- **结论 ②（断线提示）**：`You have been disconnected.` 的触发点定到指令，且**就在每帧跑的 `_process` 里**：三条串各只有 **1 条 `lea`** 且全落同一小段 —— `DisconnectedLabel` `0x1bda47`（`r8d=0x11`=17 字节）· `You have been disconnected.` `0x1bda58`（`edx=0x1b`=27）· `DisconnectedPopUp` `0x1bda73`；指令：`0x3a7436 lea rcx,…` + `0x3a7448 call 0x3ab290`（按名字取节点）· `0x3a74a5 lea rsi,…` + `0x3a74b4 mov edx,0x1b` + `0x3a74b9 call 0x3ec410`（`set_text(&str,27)`）· `0x3a754e lea rsi,…`。`tools/addr_probe.py fde 0x3a7436` ⇒ 所属函数 `0x3a5760..0x3aa696`（size `0x4f36` = 20 288 B）= **`GraphwarRootNode::process`**（`docs/02` §17 / §63 同条）。
- **档位**：① 逐位（淡出算式与常数）· ② 逐位（串地址/立即数/唯一 `lea`）+ 观测（进这条支路的判据 = `GraphwarGameClient` 句柄）
- **否证：T84 登记的「断线时我方没弹提示」不成立** —— 两侧**同一帧都弹了**。当时量到的 **22 925 px** 真因是「对局拆场」的**两处视觉状态**（同一帧 #35 按 `max|Δ|>8` 把 22 375 px 拆成两块）：顶部 `ShowExtraButtons`(∨) 翻回启用 **12 552 px** + 棋盘黑框缺「client 在场」绘制闸门 **8 797 px**（后者收口见 §161）。⇒ 预注册 **B2（22 925 → ≤2 000 px）未达，且它的前提已被证伪**。
- **⚠️ 采集天花板（本节最该记住的一条）**：淡出段**拍不到**不是判据没生效 —— `import -window` 的**单帧成本 ≈1.0 s**（实测 phase2 → 服务端关连接 8.18 s 恰好跨第 1→9 帧），而淡出只有 **60 tick = 1.00 s** ⇒ **一个帧间隔就跨完整段淡出**，**测量分辨率低于被判据的分辨率**。⇒ 预注册 A2/A3（"淡出段同帧存在 / 持续时间差 ≤2 帧"）**在本机不可测**（不是判红）；要测必须换采集手段（读 `update_function_fade` 的实参，或提高采样率）。
- **未知**：`GraphwarPlane::draw` 那条 `test rbx,rbx` 绘制闸门只是**推断的一半**（「指令上只有这条闸门能解释」≠ 已证），缺的证据 = 在断线前后读 `[容器+0x1f8]`（该字段在本模块归属内 0 写点，见 §145）。
- **证据/复跑**：`fixtures/pixel_leftover_plan.txt`（预注册，先于代码与读数）· 判据文件 `fixtures/frame_diff_thresholds.txt` sha256 `9cc9fcda…` / `fixtures/frame_capture_freeze_plan.txt` `aa23b64d…`（`--json` 里 `thresholds_ok=true`，一个数没改）· 停帧判据用**两侧串行 + 私有 netns**（wrapper 见 `.agent-work/cap_freeze.sh`，已失效 ⇒ 按 `tools/frame_capture.py` 重搭）

## 147. `setup_control`（52 vs 21）与 `graphwar_event`（31 vs 0）的「缺口」定性：真缺 2 个函数 + 一个纯类型文件

- **结论 ①（`graphwar_setup_control`）**：52 条逐条定性 = implemented **11** / `real-missing` **3** / `na:gdext-glue` **18** / `na:other` **20**（drop-glue 8 + closure-in-fn 12）。那「31 条差」= **12 gdext 胶水 + 8 drop glue + 7 父函数体内闭包 + 4 手写方法** ⇒ **真缺口 2 条**（`clear_state` / `enable_play_chat_button`）+ 1 条「我方有函数名没函数体」。**不是 33 条工作量。**
- **结论 ②（`graphwar_event`）**：它是一个 **≥1154 行的纯类型/枚举定义文件**（72 个 `*Event` 结构体 + 主枚举 `GraphwarEvent`），机器码里**只有 3 个手写方法**（`serialize` / `deserialize` / `make_new_connection_request_event`）+ 3 `#[derive(Clone)]` + 3 serde derive impl + 22 drop glue —— **没有「业务函数群」**。
- **为什么 `lin527 = 0` 是正常的**（不是缺口、也不是全复原了）：该模块的函数体里**一个 `panic::Location` 都没有**（Linux 5301 个 Location 里 0 个指向它），手写方法用的是**把 `file:line` 直接写进消息文本的 `format!`**，不是 `panic!` ⇒ 进不了按 Location 建的 527。31 这个数本身也是 census 产物（31 vs 106）。
- **判据（新增只有一条 R4，其余逐字继承）**：**「Linux 侧没有」≠「原版没有」** —— 必须先排除三种解释：① 该函数**没有 `panic::Location`**；② 归属被多数投票压到别的模块；③ 被内联。（`graphwar_event` 与 `clear_state`/`enable_play_chat_button`/`on_visibility_change` 是①，`init` 是③。）其余继承 T82 `fixtures/f3_triage_plan.txt` §1–§3 / T86 §134.3 的五类 + `VOL_CAP = 0x800` + T89 调用形态闸。
- **证据**：`fixtures/gap_setup.tsv` · `fixtures/gap_event.tsv` · `fixtures/gap_setupevent_plan.txt`（预注册，勘误追加在 §11，判据一个字没改）· 复算用 `$AND`/`$X86` 两份原版 `.so`
- **落码（观测档）**：`enable_play_chat_button`（arm64 `0x4ca2f4`，76 B）+ `on_visibility_change` 按证据补实（arm64 `0x4c91e4`，140 B），各带单测。
- **不落码 + 缺什么（诚实清单）**：`clear_state`（arm64 `0x4c6878`，804 B）缺 **4 个 `onready` 字段的节点名**与**一张 `bool → Texture2D` 表的类型** ⇒ 按 T45 纪律不编语义；`process`（arm64 `0x4d00a8`，13564 B）我方没有 `fn process`（性质见 §147.6）。
- **与旧台账/任务书的冲突 5 条**：只报告不改，逐条在 plan §11 勘误。

## 148. `entity_drawer`（29）与 `graphwar_plane`（27）两块「最大缺口」的定性：真缺口 7 个源码函数（4 + 3，不是 3 + 0）

- **结论**：`entity_drawer` 29 条 = implemented **7** / `real-missing` **4** / `na:gdext-glue` **13** / `na:other` **5**（drop-glue 4 + closure-in-fn 1）⇒ **源码函数 11**；`graphwar_plane` 27 条 = implemented **5** / `real-missing` **3** / `na:gdext-glue` **13** / `na:other` **6**（drop 4 + closure 2）⇒ **源码函数 8**。两块真缺口合计 **7**（不是「entity 3 + plane 0」）。
- **证据**：`fixtures/gap_entity_drawer.tsv` · `fixtures/gap_plane.tsv` · `fixtures/gap_drawers2_plan.txt`（预注册）· 复算 `$WT` = 本节工作树
- **档位**：观测（逐条定性 + 槽→thunk→`(类名,方法名)` 字面量）+ **逐位**（`on_resized` 的方法名、`get_entity_*` 的偏移与常数）
- **落码 5 条**：`get_entity_skin_sprite` / `get_entity_face_sprite` / `get_entity_hat_sprite` / `get_entity_name_label`（`entity_drawer`，一个 commit，四者互为前提）+ `graphwar_plane::on_resized`（一个 commit）；各带单测（4 + 2 条）。
- **顺手解掉两条旧悬案（价值高于落码本身）**：① **`on_resized` 里 3 次 `Control::set_*` 的方法名**（`docs/16` §23.3 / 本模块 `UNKNOWNS` 第 3 条）= **`Control::set_size` ×3 + `Control::get_size` ×1**，判定路径 = 槽 → thunk → `(类名, 方法名)` 字面量，逐位；② **`+0x1f8` 闸门在这两个模块里只有读点、0 个写点**（12 个读点逐条列出）⇒ 该字段的写点必须去别的模块找（`docs/06` §145/§146 是同一条线索）。
- **方法学（新增可机判的一步）**：引擎方法定名用「槽 → thunk → `(类名,方法名)` 字面量」三段对齐，并带 **C2 自校验**（拿已知方法名的槽做正对照），不靠反编译注释猜。
- **不落码 + 缺什么**：`clear_state`（x86 `0x4bded0`）—— 3 个被调 thunk **没有** `(名,长度)` 字面量对 ⇒ **方法名定不了**；`update_entities`（`0x4be270`）—— `queue_free` 的对象字段未定。
- **与旧台账/任务书的冲突 7 条**：只报告不改，逐条见本节原文（已归档到本分支 commit）。

## 149. `graphwar_nodes`（29 vs 11）与 `player_showcase`（17 vs 10）：一个是「18 条没 Location 的真业务」= 2 个源码函数，另一个整块是分母假象

- **结论 ①（`graphwar_nodes`）**：29 条 = implemented **4** / `na:other`（own-generic-mono）**7** / **`real-missing / denom:no-loc` 18**。那「25 条差」= **18 条真业务（在 527 分母外）+ 7 条已裁的自身泛型单态化 + 0 条「进了分母却没实现」**。模块结构 = **11 个薄壳 + 17 个 `_rec` + 1 个 `_type_rec`**。
- **结论 ②（`player_showcase`）**：17 条 = implemented **4** / `na:gdext-glue` **13**（527 内 6 + 分母外 7）⇒ **`real-missing` 0**。那「13 条差」**整块是分母假象**（gdext 宏产物，源码层等价物就是 `#[godot_api]`/`#[derive(GodotClass)]` 属性本身）。
- **真实待写源码函数（本节主产出）**：`graphwar_nodes` = **2**（落完即剩 0）· `player_showcase` = **0** ⇒ 两块合计 2，已落 2，**剩 0**。
- **证据**：`fixtures/gap_nodes.tsv` · `fixtures/gap_showcase.tsv` · `fixtures/gap_nodes_showcase_plan.txt`（预注册）
- **落码 2 条（18 条机器码 → 2 个源码函数）**：① `GraphwarNodes::get_node_by_name_rec<T>`（x86 **17 个单态化** `0x3ab990…0x3af0a0`，arm64 真名逐字）→ `src/graphwar_nodes.rs:841`；② `GraphwarNodes::get_node_by_type_rec<T>`（x86 `0x3af430`）→ `:892`。**档位：观测**（真值链指令级，逐条在原文）。
- **悬案推进 2 条**：`unknowns()` 旧第 2 条（11 个 x86 函数是薄壳还是 `_rec`）与旧第 4 条（名字比较语义）**从推断/未知升到观测**；空出的位置换成新发现的 2 条未知。
- **自审**：两条落码的自审**抓到 1 处设计错**（当轮已改，逐条见原文）。⚠️ **落码不动「机器码三口径」**的理由见 §149.6：这 18 条本来就在分母外 ⇒ 落了不抬 A/B。

## 150. 客户端流程层四条语义遗留：①③④ 落码（deadline / 时钟归一 / 倒计时换轴），② `set_turn` 只拿到结论（缺三样，接不了）

- **结论 ①（同时回合 deadline）**：接上了 —— `round_open_with_deadline()` + 每帧/每次提交后查 `round_should_resolve`，**死锁的复现与解除都有断言**（无 deadline 时 `now=1e6` 仍 false；`now==deadline` ⇒ true）。判据源 = `Match::handle_tick`（x86 `0x470840`）第二段，边界 `>=` 来自 `0x4709de` 的 `jb`（**逐位**）。P25 的公告规则**没搬**（只把前置打通）。
- **结论 ②（`TurnManager::set_turn` `0x4638f0`）**：签名 **`set_turn(&self, player_id: u32, soldier_id: u32)`**（逐位），**6 处写入目标**逐条指到指令，生产者用 `callers` 查清 —— 但**接不了**，缺三样：(a) 读路径对等物（原版读 `get_current_turn_players` `0x4627c0` / `get_current_turn_soldiers`，而**同时回合支返回玩家表全部键、不按 alive 过滤**；界面要的是「这一条公告的 (player, soldier)」⇒ 对等读法是 `current_player()`/`current_soldiers()`）；(b) 换源之后的**像素/自检对照**（`_apply_online_turn()` 与 `_active_soldier()` 都会动，`match_ready`/`match_play` 的射手就由这两字段决定）；(c) 与 ①③④ 同批改动叠加会分不清谁改了画面。**无代码，诚实登记。**
- **结论 ③（两台同源时钟归一成一架）**：平面 `drive_frame` 把 `TickEvent`/`TickRequest` **drain 成计数**（`take_tick_requests()` / `tick_connected()`），`GwFlowClock` **不再持钟**（删 `handler`/`carry_ns`/`drive`/`connected`/`tick`）；节奏等价性有单测（同一串 delta ⇒ 逐帧条数序列相同，plan 判据 P3-3）。逐位：`0x51849f call rbp → 0x3d3630`，Location `graphwar_event_handler.rs:467`。
- **结论 ④（联机倒计时换轴）**：`剩余秒 = saturating_sub(end_of_turn_tick, now_tick) / 60`，两个操作数**同一根 60 Hz 绝对 tick 轴**（`now_tick` = 平面那台 `GraphwarTickHandler.current_tick`）；本地局**不动**（本地没有服务端 `EndOfTurnInfo`）。逐位：`0x3dcd2c`/`0x3dcd35`/`0x3dcd47`/`0x3dcd49`/`0x3dcd4c`；宿主 `0x3dcbb0` 的 `locs` = `graphwar_game_client.rs`×25 + `graphwar_play_screen_control.rs`×18。
- **证据/落地**：`fixtures/flow_semantics_plan.txt`（预注册，先于任何代码改动，判据 P1/P2/P3/P4）· `src/graphwar_turn_manager.rs`（①）· `src/_scaffold/flow_clock_class.rs`（④，纯函数 + 单测）· `src/_scaffold/play_flow_class.rs`（①的注入点）
- **档位**：①③④ 逐位（边界 `jb` / `call` 目标 / 5 条倒计时指令）；**② 逐位（签名/写点/发 `TurnInfo`）+ 语义推断**
- **未知（不许当已复原）**：**本地局的倒计时轴仍是推断** —— `set_end_of_turn_tick` 的唯一调用者是远端事件处理器 `0x3e2830`，本地局不经过它。
- **勘误/前提订正（5 条，判据一字未改）**：E1 任务书说这四条在 **§146.6**，实际是 **§144.6**（§146 是 T100 的像素遗留）；E2 预注册里写的节号 §148 已被占用 ⇒ 本分支取 §150（预注册正文不改，勘误记 plan §7）；E3 写范围没列 `src/_scaffold/play_flow_class.rs`，但 `RoundCollection::new(ids, None)` 的**唯一**调用点就在里面（`deadline` 字段私有、别处无注入点）⇒ deadline 只能落这里；E4/E5 **我自己的单测写错 1 处 + 一条同义反复**（`expired` 是纯时钟判据、`closed` 只影响 `should_resolve`；倒计时单测改成 `(10_800, 60) ⇒ 179`，并写清 `docs/92` §4.10「开局少 1 秒」的归因）；E7 与 t102 在 `graphwar_plane.rs` 上的重叠按 chat 约定切分（`drive_frame` 的 outbox 段归本节）。
- **⚠️ headless 基线的坑（会静默假绿）**：直接把读数当基线会拿到 **1975 而不是 1979** —— `client/tools/play_flow_check.gd` 第 15 段「真实回放」需要 `$HOME/.local/share/godot/app_userdata/Graphwar/replays/{1793897298,1783255495}`，**缺了不报失败、只是 4 条检查被跳过**（230 vs 234）。前置见 `docs/18` §10.3.4。

## 151. `graphwar_backend`（22 vs 6）与 `graphwar_game_recorder`（20 vs 2）：census 地址数 ≠ 源码函数数

- **结论**：`backend` 的 **22** 条 = **19 个源码函数**（18 方法 + 1 闭包）+ **3 条 drop glue**（落码后 F1 6 / F2 6 / F3 2 / F4 5 ⇒ 真实待写 = **7 条从零写 + 6 条要补**）；`recorder` 的 **20** 条 = **3 个源码函数**（`new` / `save_game` / `subscribe_to_events` 闭包）+ **17 条编译器生成物（85 %）**（F1 0 / F2 3 ⇒ 待写 = **0 条从零 + 3 条要补**）。⇒ 「22 / 20」是 **census 的地址数代理**，不是工作量。
- **`recorder` 的 `lin527 = 2` 之谜当场解开**：那 17 条是 `drop_in_place<Vec<EventInfo>>` / `mpmc::*` / `RefCell<GraphwarGameRecorder>` 的实例化，不是业务函数。
- **证据**：`fixtures/gap_backend.tsv` · `fixtures/gap_recorder.tsv` · `fixtures/function_coverage.tsv` · `fixtures/gap_backend_recorder_plan.txt`
- **落码 4 条（backend 生命周期，**全部标观测**；x86 侧无 Location 锚 ⇒ 不能逐字节对拍同一函数，「语义」不算逐位）**：`setup_level`（arm64 `0x406b4c` / 88 B）· `stop_client`（`0x406ba4` / 104 B）· `stop_server`（`0x406c0c` / 88 B）· `start_server`（`0x406c64` / 216 B）。**四条不显然之处**：① 守卫顺序 **先 server 槽（`0x406b50`）后 client 槽（`0x406b5c`）**，末尾是**尾调用** `b 0x48297c` ⇒ 本函数不再有指令；② `stop_client` **先读判别字（`0x406bcc`）后清客户端（`0x406bd0`）**，不是 `Option::take()` 那种一条表达式，与 `start_client_to_replay` 共用 `tag==2` 判据；③ `stop_server` **stop 之后重读判别字（`0x406c34`）**再决定 drop ⇒ 防二次析构；④ `start_server` 顺序 `0x406c94`(start) < `0x406c9c`(读旧判别字) < `0x406cc8`(drop 旧) ⇒ **先在栈上 new+start，再拆旧槽**，`new` 的第三实参**恒为 0**（`0x406c88 mov w2,wzr`）。
- **顺带结掉一个旧标注错误（`BackendField::STATE`）**：`+0x60` 一直被写成抽象的「state/mode，4 的语义未知」；其实它是**内联 `GraphwarGameServer` 槽（`0x80` 字节）的判别字，`4` = 槽空** —— 依据 = 四组 `stp q` 把 **0x80 字节整块**写到 `self+0x60`（**含判别字本身** ⇒ 它只能在对象内部）：`stop_server` 的 `0x406c1c`/`0x406c48`、`start_server` 的 `0x406c9c`/`0x406ccc`、`setup_level` 的 `0x406b4c`。⇒ `local_client_allowed(backend_state, port)` 的真实语义是「**本机联机要求后端里已经有一个 server**」（与 `setup_level`/`stop_server` 同字段同值），参数名保留只为不改调用方。
- **`fixtures/function_coverage.tsv:414` 的 `0x4d3180` 裁决**：**名字对、桶错**（应是 F3 不是 F2）⇒ T98 的观察成立。
- **顺带重新定档 3 行（复核修正，同属「名字对/桶错」一族）**：`0x514a10 button_pressed` F1 → **F2**（我方 `on_command` 只是 `"start_game"`/`"fire"` 两条命令的真值表，原版 324 B 还含取命令总线）；`0x514b40 subscribe_to_event` F1 → **F3**（它**只出现在** `src/entity_drawer.rs:3015` 的**注释**里，本模块根本没有 `fn`）；`0x515dc0 process` F2 → **F3**（`game_client.rs:754` 是 `GraphwarGameClient::process`，x86 `0x518400` / arm64 `0x40ac00`，不是同一行）。
- **悬案/遗留**：`GraphwarGameServer::stop` 的体**没读**，只观测到判据存在；逐条缺什么见 `fixtures/gap_backend.tsv` / `fixtures/gap_recorder.tsv` 的最后一列。

## 152. 分母外缺口：527 分母（按 `panic::Location` 建的）**看不见** 143 个原版源码函数 —— 88 个我方已写了、**真缺 55**；新增**第四口径 D**

- **机制（本节存在的理由）**：`fixtures/boundary_audit.tsv` 的 527 行 = 「体内引用了 `.data.rel.ro` 里某个 `src/*.rs` 的 `panic::Location`」的函数（按锚点行数多数投票定模块）。**一个原版函数只要体内没有 Location，就永远进不了分母、也永远不出现在「缺口」里** —— 既不在分母也不在分子，「没实现」于是**完全不可见**。⇒ 527 指标**同时低估缺口和低估进度**。
- **结论（读数）**：盲区 = **143 个原版源码函数 / 207 条机器码**；其中 **88 个我方 `src/` 已有同名 `fn`**（本模块 79 + 跨模块同名 9 = 弱证据）、scaffold-only 0、**真缺 55**（13 组 serde 待定 ⇒ 硬 42 / 待定 13）。
- **口径定义（一个字都不能丢）**：
  - **D_A = 336 / (527+143) = 336/670 = 50.1 %** —— 严口径，分子只认 F1 有物证；**D_B = 336/581 = 57.8 %**（对应招牌口径 B）· **D_B′ = 336/588 = 57.1 %**；敏感度 **D_A+ = (336+88)/670 = 63.3 %**（分子含分母外已落码的 88，**混档，只作敏感度**）。
  - 区间（serde 13 组待定）：`X ∈ [130,143]` ⇒ `D_A ∈ [50.1 %, 51.1 %]`、`D_B ∈ [57.8 %, 59.2 %]`。
  - **D 是并列新增，不是替代**；招牌数**一位未动**：A `336/527 = 63.8 %`、B `336/438 = 76.7 %`、B′ `336/445 = 75.5 %`。**分母变大 ⇒ 完成度下降，这正是它的价值**（`AGENTS.md` §0.2「进度按原版的分母算」）。**D_A 不是"退步了"**：D_A+ 说明离开盲区后真实覆盖率比 50.1 % 高，但**缺口清单第一次完整**。
- **集合与两条连接（判据全部继承，一条阈值没新立）**：**G** = Android `.text` 内 `.symtab` 名含 `graphwarrust` 的地址（按 `st_value` 去重）= **1244**（C0）· **L527** = `boundary_audit.tsv` 的 527 行 · **K(a)** = Android 地址 a 体内引用的**游戏** `panic::Location` 键集 `(basename, line)`，「游戏」= 以 `.rs` 结尾且不含 `/rustc/`、`/.cargo/`、`cargo/registry` · **KL(L)** = Linux 侧键集 = `boundary_audit.tsv` 的 `loc_main_file` + `loc_main_lines`（已入库、已被 T30/T82 判过，**不重扫 Linux 当输入**）· **K-join（观测档）** = `K(a) ∩ KL(L) ≠ ∅`（同一 `(file,line)`；Location 键跨构建/跨 ISA 不变 = T87 §L 轴已发表判据）· **N-join（推断档）** = android 源码身份名 == `boundary_audit.tsv` 的 `name` 列（抹 `h<hash>`/泛型/`.rs`）。
- **形态 → 类别的机械映射（复算入口）**：`drop_in_place` ⇒ `na:other/drop-glue` · `ptrcall_fn`/`varcall_fn` ⇒ `na:gdext-glue/call-shim` · `__register_{methods,constants,exports}` ⇒ `na:gdext-glue/reg-table` · `__init`/`__inner_init` ⇒ `ctor-shell` · `virtual_fn`/`virtual_call` ⇒ `virtual-shim` · `class_id` ⇒ `class-id` · `clap_builder::derive` ⇒ `na:other/clap-derive`。
- **正/负对照（先做、全过才允许出全量数）**：正对照 **24/24 条机器码、8/8 个源码函数**全部扫出（C1 t101 18/18 · C2 t102 3/3 · C3 t97 3/3，全部 `denom:no-loc` 且 `gameLOC=0`）；另有 C4a–C4d 负对照 + **C5 链路自校验 527/527 = 100 %**。
- **证据档（逐个说清）**：分子 336 = 观测 · 「体内没有游戏 Location」= **观测**（直接读 Android 侧引用，链路由 C5 背书）· 「**Linux 侧也没有**」= **推断**（Linux `.so` stripped ⇒ 「没有 Location」等于**没有任何跨构建键**，`linux_pair` 列所有 `denom:no-loc` 行都是 `—(L空)`：**结构上查不了**，不是没查；跨构建**内联差异也无法排除**）· 「该由我们写」= **推断**（Android 业务名形态 + `VOL_CAP` 体积闸 + 我方同名性）· 68 个「已实现」里名字命中 = 观测、「同一个函数」= 推断、9 个跨模块同名 = 弱推断。
- **两处前提更正**：① 任务书里 `D = M已实现/(M分母 + 分母外)` 的 **M 口径字面读法会重复计数** —— M = `964 具名(非 drop glue) − 390 = 574`，而被减数 **964 本来就含分母外那 207 条**（分母外判定完全不用 Location）⇒ `390/(964+207) = 33.3 %` **只作对照、不作主口径**；主口径按源码函数算（D_A/D_B/D_B′）。**这是本节唯一一处改口径定义，方向是不重复计数。** ② **否证 §139（T93）的「`module_container` 源码级缺口 = 0」** —— 实际是 **2 个函数**：那 48 条 = `add_module` × 25 + `get_module` × 23 两条不同源码函数，而 527 里该模块那 20 行**全部**是 `get_module_wk`（三者 Android 侧是三个不同方法）；我方都已实现，只是没 Location ⇒ 527 看不见。证据 = `fixtures/denom_outside.tsv` 里该模块 69 行 + `fixtures/function_coverage.tsv` 的 20 行（**本节不改 §139**，交台账主人裁决）。
- **缺口总账（现在能说清的）**：527 内·确证缺函数边界 **34**（观测）· 527 内·判不了 **37**（未知）· 527 外·真缺 **55**（观测 + 推断）⇒ **两端都硬 = 34 + 42 = 76**，含判不了与待定的上限 = **126**；**与 §143.6 对照**：旧的「候选真源码函数 ≈215」是**名字集合差的上界**；**X = 143** 是逐条判定结果，差的 72 条大头是宏产物 / Android 独有 / 被内联掉的名字噪声。
- **工具/复跑**：`tools/global_triage.py --denom-outside`（C0–C5 全过才写）；`fixtures/global_triage_modules.tsv` 与 `fixtures/function_coverage.tsv` 各加一列 **`lin_fns_noloc`**；两个工具都加 **`--no-noloc`** ⇒ 旧行为**逐字节复现**。判据/阈值一条没动。`$PY` = `$WT/.reference/venv/bin/python`（需 capstone）。

## 153. 分母外真缺 55 里分给本任务的 19 条：14 条落码 / 5 条写清缺什么；顺带发现**两个整模块**根本不在模块清单里

- **结论**：19 条 = **14 条落码 / 5 条未落（逐条写清缺什么）** + **1 条 bonus** `graphwar_ban_list::new`（`0x4086a0`，不在 real-missing 清单里但同模块顺手补）。1 行 = 1 个源码函数，本批无「同组多机器码」。
- **口径后果（两个口径不许混报）**：分母外真缺 **55 → 41**（名字口径：55 − 14）；其中 **2 条**（audio 的 `soldier_info_event` / `entity_removed_event`）是**命名缺口、行为语义早就在** ⇒ 按「真正新增行为语义」算 **12 条**。
- **三个数一位未动**：A `336/527 = 63.8 %` · B `336/438 = 76.7 %` · D_A `336/670 = 50.1 %` —— 原因是这 19 条体内**都没有 `panic::Location`** ⇒ 527 的分子分母都收不进它们（见 §152.1）。它们的价值是**补真实缺口**，不是抬指标。
- **本节最大发现（结构性盲区不只漏函数、还漏模块）**：`graphwar_ban_list` 与 `graphwar_version` **既不在 `docs/coverage-matrix.tsv`（79 行）也不在 `docs/02` 的 78 模块表里**，而 Linux `.so` 里它们的 Location 文件名串**出现 0 次** ⇒ 按 Location 建的模块分母看不见整个模块。两个模块是从零建起来的。
- **最值钱的一条（`replay_reader::load_game`）**：**攻下来了**，但形态与任务书设想不同 —— 它**不是「零原版证据」**，而是**函数体早就写对了、只缺 `load_game` 这个名字**（模块头已写全 10 条逐位事实）。独立复核 **12 处指令**后补真名入口，并新读到 **5 个常数**。
- **证据**：`fixtures/denom_outside.tsv` · `fixtures/function_coverage.tsv` · `fixtures/gap_denom_rest.tsv` · 方法可复跑且**不新增 `tools/` 脚本**
- **档位**：观测（逐条指令级）；未落的 5 条 = 未知（缺什么逐条写明）
- **三处前提更正**：任务书/T105 读数在本节就地改正（逐条见原文 §153.1）。

## 154. 分母外真缺 11 条：8 条新落码 + 3 条复核确认早已落 —— 真缺 57 → 46 条机器码 / 55 → 44 个源码函数

- **结论**：11 条里 **8 条新落码**（`graphwar_backend` 5 + `graphwar_crash_reporter` 2 + `backtracer` 1）、**3 条复核确认早已落**（`stop_client` / `stop_server` / `start_server`，T103 落过的 —— 按同一份 arm64 反汇编**逐指令对读**，注释与语义无误 ⇒ **未重复落**）。分母外真缺：机器码 **57 → 46**、源码函数 **55 → 44**。
- **档位**：8 条**全部观测** —— x86 侧这 11 条**都没有 `panic::Location` 锚** ⇒ 结构上**不可能**逐位对拍（同 §153.8 第 1 条的纪律）。
- **三个数（A / B / D_A / 1:1）一位未动** —— 理由不是「没干活」，是这 11 条**在 527 分母之外**（527 的分子分母都收不进它们）。
- **证据**：`fixtures/denom_outside.tsv` · `fixtures/function_coverage.tsv` · 新增单测 27 条（backend 12 / crash_reporter 8 / backtracer 7）
- **顺带纠正 6 条旧结论**：其中 **2 条是文件内注释就地改正**、4 条是新证据（逐条见原文 §154.3）。

## 155. 分母外 serde 类 16 条机器码的裁决：13 条是 `#[derive(Serialize/Deserialize)]` 展开体（改判 `na`）、3 条是原版手写固有方法

- **结论**：16 条 = **3 条 / 3 个源码组**是原版真源码函数（全是**固有方法** `GraphwarEvent::{serialize, deserialize, make_new_connection_request_event}`）+ **13 条 / 11 组**是 serde derive 的展开体 ⇒ **不该手写**，改判 `na:other/serde-derive`。
- **判据（P1 是承重的那条，是**语言事实**不是观察）**：`#[derive(X)]` **只生成 `impl X for T`，永不生成固有方法** ⇒ 名字形如 `module::Type::method`（固有）的一定是人手写的。trait impl 侧再用 **P2**（同 `(module, Type)` 存在 `__Visitor`/`__FieldVisitor` 私有类型）+ **P4**（体内 `own_game = 0` 的纯模板体）交叉。
- **T105 为什么把它们全判成 `business/real-missing`（口径天花板，不是数错）**：它用的是**按名字**的宏判据（「impl 头是不是 `Visitor`/`Expected`」），而 `<X as serde::Serialize>::serialize` 的 impl 头**天然不是** `Visitor` ⇒ 那条规则**结构上不可能**判出 `Serialize`/`Deserialize` 的 derive。
- **独立裁判（T105 自己的台账）**：这 13 条 impl 的 `__FieldVisitor`/`__Visitor` **兄弟符号**在 `fixtures/denom_outside.tsv` 里**已经是** `na:other/macro-derive`（`0x46b9f8` 那条是 `unknown/volume-gate` + `form=macro-derive`）⇒ 「同一族辅助函数判宏产物、父 impl 判业务」是台账**内部矛盾**。对照 **C2 = 13/13**。
- **落码**：**1 条函数体**（`make_new_connection_request_event`，`0x4693c0` 的 **47 条指令全读通**）+ **3 条的函数边界与全部常量**（`src/graphwar_event.rs`，配 12 条单测）。另 **2 条体没写**：体内是 `serde_json` + `chrono` + `print!`，而本 crate **零依赖** ⇒ 缺 **3 个外部 crate + 72 个载荷结构体**。
- **证据**：`fixtures/denom_outside.tsv` · `fixtures/denom_serde_plan.txt` · `src/graphwar_event.rs`
- **口径后果**：分母外真缺 **55 组 / 57 条 → 43 组 / 43 条**（−11 组/−13 条改判 na、−1 组/−1 条落码）；分母外源码函数 **X = 143 组 / 207 条 → 132 组 / 194 条**。
- **三口径（分开报）**：A `336/527 = 63.8 %` **一位未动** · B `336/438 = 76.7 %`（招牌）**一位未动** · **D_A `336/(527+143) = 50.1 % → 336/(527+132) = 336/659 = 51.0 %`**。⚠️ **涨的这 0.9 个点是分母变小（口径修正），不是做了新工作。**

## 156. 分母外「绘制/数学/弹道」11 条源码函数：7 条落成（3 条值级对拍 = 逐位）、4 条写清缺什么；顺带修掉 2 处真实差异

- **结论**：11 条里 **7 条落成源码级函数**（真名 + vaddr + 指令注释 + 单测），其中 **3 条做到值级对拍（逐位档）**；**4 条没落**，每条都写清**缺什么**（不是「没时间」）。
- **逐条（arm64 = Android 2.0.60 未 strip `.symtab`；x86 = Linux 2026-08-28，FDE 跨度用 `tools/addr_probe.py fde <addr>` 现取，**不信 `.symtab` 的 `st_size`**）**：`calculate_function` `0x3b5374`/x86 `0x3c2530`（`src/graphwar_shot_calculator.rs:288`，**逐位**）· `calculate_corrected_function` `0x3b79a8`/`0x3c5c50`（`:346`，**逐位**）· `calculate_function_offset_str` `0x3b7c70`/`0x3c5f70`（`:315`，**逐位**）· `FunctionRandomizer::adjust_tokens` `0x447390`/`0x4ee0e0`（`src/math_function.rs:635`，观测）· `EntityDrawer::update_name_label` `0x4bf690`/`0x4b9810`（`src/entity_drawer.rs:1986`）· `draw_offset_triangle` `0x4bf880`/`0x4b9a70`（`:2015`）· `EffectDrawer::step_effect` `0x444d2c`/`0x4eb450`（`src/effect_drawer.rs:575`）。
- **未落 4 条 + 缺什么**：`mutate_function` `0x4475fc`/`0x4ee3a0` · `create_random_region` `0x448160`/`0x4ef020` · `GraphwarPlane::clear_state` `0x4c3408`/`0x4bded0`（**未知**档）· `update_entities` `0x4c378c`/`0x4be270`（**未知**档）——缺什么逐条见原文 §156.4。
- **值级对拍的方法（`逐位` 档的唯一来源）**：真值 = **Linux x86-64 `libgraphwarrust.so` 的真机器码在 unicorn 下执行**（`tools/crossarch_emu.py::X86` → `.reference/analysis-repo/analysis/gwemu.py`，**真 glibc libm**）—— 与「88 条逐位结论」是**同一个执行体**，不是 `cargo test` 自证；我方喂同一组输入，判据 = 点数组**逐位** / 返回 `String` **逐字节**。
- **正/负对照**：C1 正对照复现 `fixtures/test_expectation_truth.tsv` 的 `shot/B01`（`sin(x)` 从 `(5,2)`、`step=0.01`）**PASS**（`n=2471`，整条点数组 `sha256 = 9640807e…` 与 T46 夹具逐位相同）；C2′ `x0` 改 1 ulp **PASS**；C2″ 修正常数改 1 ulp **PASS**；C3 文本 `x`→`y` **PASS**（`'x - 5.000'` vs `'y + 0.000'`）；C5 空 token 流 + ODE（`mode=1`）必须非空 **PASS**（`n=2667`）。
- **⚠️ 一条负对照失效（必须记住）**：预注册的 C2 是「`step` 改 1 ulp」⇒ **FAIL（如实记）**：点数与末点都不变 —— 1 ulp 步长差被**弦长二分容差吸收**。⇒ **`step` 的 1 ulp 扰动不是有效负对照**（采样器对步长不敏感），以后别拿它当「比较器不是空判」的证据。
- **S1 采样器 20 组 20/20 全同**（8 种 token 流 × `x0 ∈ {0,-0,5,-24.5,1e308,NaN}` × `(flip,mode)`，含空 token 流与 ODE/RK4）⇒ `calculate_function` 从「文档级归属」升到 **逐位**。
- **顺带修掉 2 处真实差异**：`calculate_corrected_function` **不补未闭合括号**（原文逐字，之前我方擅自补了）、箭头半张角 **6° → 12°**。
- **⚠️ 口径两套基点（引用时必须连这句一起引）**：① 分支基点 `9887989` = T105 的 **57 条机器码 / 55 个源码函数** ⇒ 本批 7 条落成后 **50 / 48**；② rebase 到 master 后（含 §154 的 57→46、§155 的 serde 改判 43 组/43 条、§153 的 14 条）本批与它们模块不相交、无重复落码 ⇒ **43 → 36 组 / 43 → 36 条**（此时组数=条数）。
- **证据**：`fixtures/test_expectation_truth.tsv` · `fixtures/denom_drawers_math_plan.txt`（预注册，跑完没改判据）· `tools/crossarch_emu.py`

## 157. 分母外台账刷新 + 审计：`real-missing` 43 → 10、`X` 仍 132、四口径独立复算与 `--stats` **逐项吻合**、「没有 MANUAL 层」确认成立并已修

- **结论**：`real-missing/denom:no-loc` **43 → 10 条 / 10 组**（43 − 31 落码被工具自动识别 − 1 弱证据 alt − 1 分层落码人工表）；其中 **32 条是真落码**，另 1 条（`0x4c3408`）只是**跨模块同名、不算落码**（已单独点名）。**工具自身的 `implemented` 假阳性 = 0。**
- **`X` 到底是多少（概念纠正）**：**132 组 / 194 条机器码**（= §155 改判后的值，**未变**）。任务书「落码后 X 应该更少」是**概念错误** —— 落码只在 X **内部搬行**，不动 X 本身。
- **四口径独立复算（7/7 + 4 项输入，与 `--stats` 逐项吻合）**：A `336/527 = 63.8 %` · B `336/438 = 76.7 %` · B′ `336/445 = 75.5 %` · **D_A `336/659 = 51.0 %`** · D_B `336/570 = 58.9 %` · D_B′ `336/577 = 58.2 %` · **D_A+ `458/659 = 69.5 %`**；`F1/F2/F3/F4 = 336/72/119/0` 逐行 0 行不一致；`n = 527`、`na 143/89/82`、`X 132/194` 全同。**没有人错。**
- **台账内部矛盾扫描**：**S1–S5 全部 0 条**；**S6 = 26 条**（`implemented` 只靠通用名 `new`/`init`/… 命中 ⇒ **弱证据**，已登记）；**S7 = 1 条**且正是已知的分层落码（不是假阳性）。
- **§152 那条「`--denom-outside` 没有 MANUAL 层 ⇒ 重跑会把 13 行冲回 real-missing」确认成立**（实测：无 MANUAL 重跑 13 行全部冲回，且顺带冲掉 2 条落码核对）⇒ **已修**：加 `T107_MANUAL_NA`（13 行）+ `T110_MANUAL_IMPL`（2 行）两张表 + 三条自校验，位置在 L4/L5 判决**之后**。`na:other` 504 → 504 的「0 变化」正是靠 MANUAL 层保住的。
- **三条任务书前提核查（两条要纠正）**：**P-1「`--denom-outside` 全 `.text` 特征抽取 >40 min，T108 跑一次被 kill」不成立** —— 本机实测 `--control-only` 两次 **15.716 s / 15.519 s**，完整跑同样 ~16 s ⇒ 台账长期过期**不是性能问题，是没人跑**（建议纳入常规门槛；可证伪边界：只对本机 + 本提交成立）；**P-2 成立**（43 条没回写、`src/` 里那批落码都在，31 条逐条给了 `file:line`）；**P-3 概念错误**（见上）。
- **刷新后的行分布（`form × verdict`，机器码行）**：`denom:in` 365→365 · `implemented/denom:no-loc` 142→**176** · `implemented-alt` 9→8 · `real-missing` **43→10** · `na:gdext-glue` 176→176 · `na:other` 504→504 · `unknown` 5→5 · 合计 1244→1244。
- **证据/复跑**：`fixtures/denom_outside.tsv` · `.reference/venv/bin/python tools/global_triage.py --denom-outside --check-ledger`（~11 s、幂等、只读）· `tools/function_coverage.py --stats`

## 158. 模块分母 78 → 82：Location 口径看不见**整模块**，未 strip 的符号表把它补回来

- **结论**：模块分母 = **82 = 66 个 `scope=graphwar` + 16 个 `scope=other`**（旧读数 **78 = 62 + 16**）。**三个读数必须一起给**：`N_2.0.60(J1') = 82`（总账用这个）／ `N_2.0.60(J1) = 81`（差的 1 个 = `time_probe`）／ `N_union(J1') = 82`（并上 2024-07-30 版的 78 个名字，并集不多 ⇒ 没有「只有老版才有」的模块被漏掉）。
- **为什么会漏（机制）**：清单原先**按 Location 反推** —— `.so` 里没有 `src/<模块>.rs` 字面量 ⇔ 该模块一个 panic 点都没有 ⇒ 一个锚都留不下 ⇒ 「这个模块不存在」。实测矩阵里 **11 个模块**属于这种。**漏的不是函数，是整个模块。**
- **补了 4 处**：3 个**整模块缺行** + 1 个 **scope 记错**。`graphwar_ban_list` / `graphwar_version` **已实现**（§153 已落码，观测档）；`graphwar_id_maker` / `time_probe` **未实现**（`未做`）；`graphwar_texture_loader` 只是分类改（`other` → `graphwar`），不是新模块。
- **判据三档（预注册，跑完没改）**：模块名 = 符号路径的**第 2 段**（`graphwarrust::<m>::…`；类型名/方法名/闭包/静态项名都在第 3 段及以后 ⇒ 天然不算模块）。**J1'** = demangle 后符号文本**任意位置**出现 `graphwarrust::<m>::`（含 `<… as Trait>` impl 头、泛型实参位置）⇒ **82，分母用这一档**（Rust 名字解析要求模块存在，且与 `docs/02` §18.3 把 0 函数 0 方法的 `graphwar_game_info`/`time_probe` 也算模块一致）；**J1** = 符号**定义路径**以 `graphwarrust::<m>::` 开头（`FUNC`/`OBJECT`，`LOCAL` 也算）⇒ **81** = 「确实编译出过函数/静态量」那一档；**J1-FUNC** = 只数 `FUNC` ⇒ **65**，**不用**（`graphwar_id_maker` 只有 `OBJECT`，用它就会漏模块）。
- **「Android 65 个模块」对不对**：**数法对、口径窄** —— 65 只数 `FUNC`，漏掉 `graphwar_id_maker`（该模块在 Android 只剩 **1 个 `LOCAL OBJECT`** `get_unique_id::CURRENT_ID`，`get_unique_id` 本体已被内联）；按 `FUNC + OBJECT` 数是 **66**。
- **函数分母没动**：527 / 527，逐位 89 / 观测 435 / 推断 3 **一位不变**（新增模块的 `orig_funcs` 都是 0 —— 它们在 Location 口径下本来就没有函数）。另开 `sym_funcs` 列（Android `FUNC`，合计 **740**）是**另一条轴，不并入 527**。
- **模块级完成度 78/78 = 100 % → 80/82 = 97.6 %**：⚠️ 这是**分母变大导致的下降**，不是「又发现 4 个模块的活」——补的 4 处里 **2 个（`ban_list` / `version`）是已经做完却不在分母里**（旧读数的 100 % 里有 2 个是白送的），真正没做的只有 **2 个**。
- **证据来源与局限**：主证据 = `.reference/steam/android-2.0.60/libgraphwarrust.so`（arm64，`file` 报 **not stripped**，与逆向目标同版本）；旁证 = 2024-07-30 版（⚠️ **本机没有这份二进制** ⇒ 只能拿**已入库**的 `docs/02` §18.3 那张 78 行清单当输入，**不能当场重跑**，PC5 就是用它做跨版本对照）。两版都要看因为**单版会漏也会多**（`graphwar_crash_reporter` 在 2024 版完全没、属两年间新增；`time_probe` 只出现在泛型实参位置）。解名**只依赖 binutils**：`readelf -sW` + `c++filt -s rust`（legacy `_ZN` 与 v0 `_RN` 一起解；v0 里 crate 写作 `graphwarrust[<hex>]`），**不依赖 capstone / Ghidra / pkl** ⇒ 换台机器也能重跑。
- **证据/复跑**：`fixtures/module_denom_plan.txt` · `tools/module_map.py` · `docs/coverage-matrix.tsv`

## 159. 527 分母内 F3「确证缺函数边界」33 条全量取证：落 5 条（4 真落码 + 1 修扫描器假阴性）、28 条写清缺什么

- **结论**：33 条 → **28 条**未闭合；**落 5 条**（4 条真落码 + 1 条修扫描器假阴性）；28 条**逐条**写清缺什么。读数变化：F3 **119 → 114** · F1 **336 → 341**（F2 72 一条未动）· 口径 A `336/527 = 63.8 %` → **`341/527 = 64.7 %`** · 口径 B（招牌）`336/438 = 76.7 %` → **`341/438 = 77.9 %`** · D_A `336/659 = 51.0 %` → **`341/659 = 51.7 %`**。
- **落的 5 条（逐位归档）**：`remove_all_players` `0x4737a0`（`0x214`）· `remove_soldier_from_player` `0x476830`（`0x1e7`）· `set_player_num_soldiers` `0x476320`（`0x18e`）· `request_remove_player` `0x475590`（`0x316`）→ `src/graphwar_game_state_manager.rs`；`GraphwarModeManager::send_all_info_events` `0x5185a0`（`0xfd`）→ `src/graphwar_mode_manager.rs:353`（**函数体本来就在**，是扫描器把它误判成 F3 ⇒ **这条是"修扫描器假阴性"而不是落码**）。
- **严格 1:1 一位未动**（`264/527 = 50.1 %`）：5 条全是 `name` / `name-soft` 指认，**没有提高 1:1 的上限** —— 这是「招牌 B 涨 1.2 个点、但严格口径不涨」的正确解释方式。
- **证据/复跑**：`tools/function_coverage.py --stats` 的 `F3 三组` 行 · `fixtures/function_coverage.tsv` · 逐条缺什么见 `fixtures/f3_boundary.tsv`
- **档位**：落码 4 条观测 / 逐位（逐条在 `fixtures/f3_boundary.tsv` 的判据列）；未闭合 28 条 = 未知（缺什么逐条写明）
- **遗留**：X（分母外 132）**未复核** ⇒ D_A 的分子分母都可能在小数位后漂，引用 D_A 时说明这一点。

## 160. 分母外「难啃但可攻」6 条：4 条落码（实参值全解）、1 条复核 PASS、1 条只落证据不落函数体；T109 的三条前提被逐条证伪

- **结论**：6 条里 **4 条落成源码级函数**（`user_args` / `append_debug_text` / `append_function_entry` / `update_buttons_background_in_vbox`）、**1 条复核 PASS 未改码**（`print_help_and_exit_if_requested`）、**1 条只落「证据 + 常量」不落函数体**（`insert_button_in_vbox` —— 分支布局仍是推断，**写个空壳比不写更坏**）。分母外 `real-missing` **10 → 6**（X 仍 132）。
- **否证 ①（T109 §153.4-①）**：「`user_args` 体内是 `Args::augment_args` 的 **5752 B** derive 展开 ⇒ 不引 clap 就落不了」**不成立** —— `.symtab` 里 `_<…Args as clap_builder::derive::Args>::augment_args` 是**独立符号** `0x3b0bd8` / 5752 B，而 `user_args`（672 B）体内**没有任何 clap builder 调用**。
- **否证 ②（T109 §153.4-③）**：「`insert_button_in_vbox` 需要**插入下标**（`len` 与插入位置的关系）」**不成立** —— 3 条 `Node::add_child_full`（`0x44fbf4`/`0x44fcd0`/`0x44fd48`）实参都是 `(force_readable_name=false, internal=0)` = **append 到末尾**，体内**没有任何 `move_child`/`add_sibling`**。（第三条同源前提一并推翻，逐条见原文。）
- **`insert_button_in_vbox` **证死**的三件事（观测，已写进模块常量 + 单测）**：① 新建节点类是 **`HBoxContainer`**（`0x44fb70 bl construct_engine_object::hda9be1bf82a23c18` → `0x4b89b8 bl <HBoxContainer as GodotClass>::class_id` → `0x7ef13c bl classdb_construct_object`）；② `add_child(node, force_readable_name=false, internal=0)` = **append，没有下标**；③ 「这一行还能再放一个」的判据是**子节点数 < 3**（`0x44fb24 cmp x0,#3` + `0x44fb28 b.lo`）。
- **逐条（arm64 → x86 FDE → 落点）**：`user_args` `0x3ab2bc`/672 → `0x3b5390`/`0x328`（候选名）→ `src/graphwar_root_node.rs:3544` + `:3567` · `print_help_and_exit_if_requested` `0x3ab19c`/288 → `0x3b5290`/`0xff` · `append_debug_text` `0x3deec8`/436 → `0x3d93c0`/`0x1c7` → `src/graphwar_play_screen_control.rs:2254` · `append_function_entry` `0x3df07c`/1424 → `0x3d9590`/`0x5bc` → `:2313` · `insert_button_in_vbox` `0x44fa48`/1012 → `0x4f7bb0`/`0x49d`（推断配对）→ `src/graphwar_player_screen_control.rs:1237`（只常量） · `update_buttons_background_in_vbox` `0x450020`/1180 → `0x4f8330`/`0x438` → `:1301`。
- **本节核心交付（最值钱）**：`append_*` 的**实参值全部解出**（颜色 / 字号 / outline / **零宽空格替换表 ×7**，每项都指到 `.rodata` 槽地址**与值**）+ `user_args` 的**取参语义**（解释了 `docs/09` §9.3 挂着的那条「CLI 完全不生效」）+ **5 条 CLI 参数全表**（id / 长名 / 类型 / 必填 / help 原文 + 槽地址）。两条 `append_*` 前 5 步完全相同，作用对象都是 `self+0x38` 的 `RichTextLabel`（与 §153 的 `clear_state` **同一字段**）。
- **「落了」的四条判据**：真名 + 函数体第一段注释写 vaddr/字节/关键指令链 + 每个实参常数指到 `.rodata` 槽或立即数 + 单测期望值来自反汇编。
- **档位：全部观测，不能标逐位** —— 两构建逐指令同构、常量槽同值，但**没有运行时对拍**（这两条是 gdext 引擎调用，没有可隔离执行的输入/输出），按 `AGENTS.md` §0.3 不算逐位。
- **证据**：`fixtures/denom_outside.tsv` · `fixtures/denom_rest2_plan.txt` · 逐条的常量槽/值对照表在原文 §160.2

## 161. 断线「对局拆场」两处视觉状态收口：顶部 `ShowExtraButtons`(∨) 不再「灰翻绿」、棋盘 3 px 黑框补上原版的「client 在场」绘制闸门

- **结论 ①（`ShowExtraButtons.disabled` 只有一个写者，且是原版脚本自己）**：`ShowExtraButtons.gd::_on_size_changed()`，判据是纯版式量 `extra_y >= target_size`（`extra_y = PlaneContainer.size.y − size.x/1.66667`，`target_size = LeftTopButtonsContainer.size.y`），**触发源只有 `PlaneContainer::item_rect_changed` 一条信号**。**没有 Rust 侧第二写者**：真 `libgraphwarrust.so`（10 227 896 B）**全文**里 `ShowExtraButtons` 出现 **0 次**。
- **那条「0 次」的正对照（负结论必须证明扫描器活着）**：同一文件里 `DisconnectedPopUp` 命中 **1 次**（= vaddr `0x1bda73`）、`GraphwarButton` 命中 **4 次** ⇒ 扫描器有效，等价扫描换个串就能命中。
- **原版断线时为什么不翻回启用（观测 + 推断）**：**因为它根本不重算** —— 断线那一刻 `item_rect_changed` 不触发（窗口/容器尺寸没变），上一帧算出的 `disabled = true` 就那么留着。**推断档**，缺 frida 读 `BaseButton::disabled`；两头夹住它的是「原版像素上从头到尾是灰面」+ §146.3.2 的断线路径只有 `disconnect()` + 弹窗、**不动**屏上控件态。
- **我方为什么翻回（观测）**：**我方自造了第二个写者** —— `_set_replay_layout(false)` 里那行 `_show_extra_button.disabled = on`（`on = false` ⇒ 启用），而断线路径 `App._on_net_disconnected → end_match() → _set_replay_layout(false)` 正好走到它。**改法**：删掉那个自造写者，`_set_replay_layout()` 与 `_update_view_geometry()` 都改成调 `_show_extra_button_disabled()`（= 原版那条判据的逐句复刻，**单一口径**）。
- **结论 ②（棋盘 3 px 黑框 = 缺一条「client 在场」绘制闸门，**逐位**）**：`0x4b614c test rbx,rbx` 的 `rbx` 来源 = `0x4b5f2c mov rbx,[r12+0x1f8]`，`r12 = [rdx+0x1668]` = **模块容器**（`Rc<RefCell<ModuleContainer>>` 的**载荷指针**：`[r12]` 强计数、`[r12+0x10]` = `RefCell` 借用旗标（`0x4b5f17..0x4b5f23` 借出置 −1）、`r12+0x1f8` = 载荷 `+0x1e8`）；**值是 `GraphwarGameClient` 句柄**（`Option<Gd<…>>` 的 0 / 非 0）。
- **闸门关掉时跳过什么（逐位，这条决定了它的语义）**：`0x4b614f je 0x4b6a6a` ⇒ 跳过 `0x4b6155..0x4b6a69` = **棋盘框（`draw_rect` @ `0x4b61ab`）+ 整段喂点循环（`0x4b6339..0x4b6a13`）**；`0x4b6a6a` 起是 **gdext `upcast_ref` 的 drop 循环**（`@0x1c21a7 "upcast_ref"`，与绘制/喂点无关，两条路径都到这里）。
- **档位**：① 原版源码（pck 内 `.gdc` 反编译 `recovered-src/ShowExtraButtons.gd`，与 `client/src/views/ShowExtraButtons.gd` `cmp` **逐字节相同**）+ 逐位（全文件字节搜索）+ **推断**（原版为何不重算）；② **逐位**（指针链 + 跳转目标 + 槽地址）。
- **证据/复跑**：`recovered-src/ShowExtraButtons.gd` · `fixtures/frame_diff_thresholds.txt` · 两侧串行 + 私有 netns 采帧（判据见 `fixtures/frame_capture_freeze_plan.txt`）

## 162. F3 三条重函数的分段复原：段表（19 + 5 + 5 段）+ 落 1 条（`0x3c2bc0`）+ 叶算术段值级逐位（300 例）

- **结论**：三条重函数**只落 1 条**，另两条**只给段表**（段表把「还缺什么」精确到**段号**，是本节的第二交付物）。
- **逐条**：① `0x3c2bc0`（FDE `0x308d` = **12 429 B**）= **`GraphwarShotCalculator::calculate_shot_results`**，**19 段** / 2624 指令 / 530 块 / 14 SCC ⇒ 落了**函数边界 + 5 个数据结构 + 6 个段函数**（S1/S2/S3/S5/S6/S8/S14/S15–S19），**值级对拍 = S6/S15 的三对像素换算 300 例逐位**，**F3 → F1**（`pin=name`，机判）。② `0x467530`（FDE `0x1517` = 5 399 B）= `GraphwarPathCalculator::calculate_paths`，**5 段** / 1220 指令 / 166 块 / 2 SCC ⇒ **只有段表**，F3 不变。③ `0x51d080`（FDE `0x1b06` = 6 918 B）= `GraphwarFunctionEvolutionator::calculate_functions_old`，**5 段** / 1407 指令 / 277 块 / 2 SCC ⇒ 段表 + **T71 三问的判据函数**（`variant_b_converged` + 两个步长常量 —— T71 对 `0x51d080` 的三问**全部答到指令**），F3 不变。
- **为什么只落 1 条（判据，不是偷懒）**：另两条的**主体**是 901 / 907 条指令的**单一 SCC**（`0x467530` 的 P2 = 97 块、`0x51d080` 的 V2 = 176 块），**没有逐块读完**；预注册 §5 第 4 条把「整函数一次落地」列为**禁止项**（2624 / 1220 / 1407 条一轮写完 = **编语义**）。
- **证据**：`fixtures/f3_heavy2_plan.txt`（预注册）· `fixtures/f3_heavy2_segments.tsv`（段表）· `tools/addr_probe.py fde <addr>` 现取 FDE 跨度
- **档位**：① 函数边界/结构 = 观测 + **逐位**（叶算术段 300 例）；②③ = 观测（段表）；③ 的判据函数真值来自 **6 条指令的分支极性**，**不是执行对拍** ⇒ 不标逐位。
- **读数**：F3 **114 → 113**。

## 163. F3「named-miss / register-only」5 条逐条取证：4 条落码，`setup_and_start_game` 只解出骨架如实不落

- **结论**：5 条 = **4 条落码**（`request_fire_function` 的两格语义全解 · `generate_terrain` · `is_leader` · `request_change_team`）+ **1 条只解出骨架、如实不落**（`setup_and_start_game`）。F3 **114 → 110**；口径 B **`341/438 = 77.9 %` → `344/438 = 78.5 %`**。
- **判据（落码前冻结，跑完没改口径）**：`fixtures/f3_namedmiss_plan.txt` 的四条 **C1 边界 / C2 语义 / C3 单测 / C4 接线**，五条各自写死「取证方法 + 期望落点」；地址一律 **ELF vaddr**（Ghidra = +`0x100000`，**只加一次**）。
- **两格语义全解（`request_fire_function` = x86 `0x4754c0`，197 B）**：T111 §159 原文说「只差 `data+0x48` 那个 `Vec` 与 `data+0x11c` 那一位的语义」，两格都钉死 —— **数据 `+0x11c` = `is_server`（权威侧标志）**：客户端 `false` / 服务端 `true`；**唯一写点 = 构造器**（x86 `0x522d3e mov byte ptr [rbx+0x134], al`，对象口径；`data = 对象 + 0x18` ⇒ 数据口径 `+0x11c`；arm64 同位 `0x419634 strb w22,[x19,#0x134]`），**实参由两个 `new` 调用点给出**：`GraphwarGameClient::new` 传 **0**（`mov w3, wzr`）、`game_server` 侧传 `true`。数据 `+0x48` 是**待开火表**（其登记半边见 §165，**不在 `request_update_function`**）。
- **跨架构互证方法（新固化，后面几条都靠它）**：本机有**未 strip** 的 arm64 2.0.60 `.so`，`tools/arm64_sym.py` 直接给**真名** ⇒ 那些「x86 只有 `panic::Location` + 弱预测名」的条目，可以拿 arm64 同名符号的**逐指令结构**对照，**连被调者是谁都能直接读出来**，不用猜单态化实例的型（例：`$PY tools/arm64_sym.py find 'request_fire_function|generate_terrain|is_leader|request_change_team|setup_and_start_game'` ⇒ arm64 `0x4a9f5c`/936 `request_change_team`、`0x4aa614`/1184 `setup_and_start_game`、`0x4ab6c8`/224 `request_fire_function`）。
- **证据**：`fixtures/f3_namedmiss_plan.txt` · `tools/arm64_sym.py` · `tools/addr_probe.py`
- **档位**：4 条落码 = 观测（逐指令 + 跨架构对照 + 单测期望值来自反汇编）；`setup_and_start_game` = 骨架推断（如实不落）。
- **未知**：`setup_and_start_game` 只到骨架，剩余缺口见 `fixtures/f3_namedmiss.tsv`。

## 164. 联机局的 `TurnManager` 实例：原版每局由 `GraphwarGameClient::new` 注册进模块容器 —— 我方缺的是**实例生命周期**，不是写路径

- **结论**：原版**一台客户端一局**、每局新建一台 `TurnManager` 注册进模块容器；我方**写路径早就接上了**（T49 `b8173fb` 已把 `TurnInfo → turn_manager().set_turn` 接进 `dispatch`），缺的是**实例的生命周期** —— 我方容器是**进程级单例**、装配时灌了 2 个**演示玩家**、且跨局复用 ⇒ 线上 `TurnInfo` 写进「演示 + 上一局」那一台。**§150 担心的 `set_turn` 接线问题，根因不在签名/写点，在这里。**
- **创建点（观测）**：`GraphwarGameClient::new`（x86 `0x517690`）里 `0x517cbe call 0x463790`（`GraphwarTurnManager::new`）+ `0x517cc9 call 0x46a030`（`add_module::<GraphwarTurnManager>`）。这条 `add_module` 单态化**全 `.text` 只有 2 个调用点**：客户端 `0x517cc9`、服务端 `0x45122a`（`game_server_thread`）。
- **存放在哪（观测）**：模块容器 `Rc<RefCell<GraphwarModuleContainer>>`（`HashMap<TypeId, Rc<dyn Any>>`）；容器 `Rc` 由 `new` 申请（`0x517812` 分配 **`0x48` = 72 B**）并存进 **`GameClient+0x40`**（`0x517f1d mov [r12+0x40],r15`）。Godot 侧那条链 = `[root+0x1668]`（单元）→ 载荷 `+0x220`（单元 `+0x238`）→ **同一个容器**（`0x4b2966`/`0x4b29a9`/`0x4b2b08`/`0x4b2b24`/`0x4b2b28`、`0x3afd51`/`0x3afd6e`）。
- **生命周期（观测）**：`GraphwarGameClient::new` 的**三个调用者全是** `GraphwarBackend::start_client_to_*`（`0x514f20` 回放 / `0x515590` 本地服 / `0x5159a0` 远端服，经 **GOT 槽 `0x9bc458`**）⇒ 一台客户端一局。
- **`set_turn` 的宿主（观测）**：`GraphwarRemoteEventHandler::handle_server_remote_event`（`0x3e2830`）的 `TurnInfo` 臂 —— `0x3e313b call 0x46ce20`（`get_module_wk::<GraphwarTurnManager>`，**取不到就什么都不做**）→ `0x3e3164 lea rdi,[r15+0x18]` → `0x3e3170 call 0x4638f0`（`0x46ce20` 已复核 = `MODULES` 表里 `wk` 那一槽）。
- **接上了什么**：`GwTurnDriver.online_begin_match()` = 重做 `new` + `add_module` 两步，把容器里那一台换成**空表**（只结转 `turn_mode`）；`play_screen.gd::_begin_online()` 调它；**写路径仍是原版那条**（`dispatch → set_turn`），**读路径不换**（界面仍以 `room["turn"]` 为准）。
- **证据/落地**：`src/_scaffold/play_flow_class.rs` · `client/src/screens/play_screen.gd` · 探针：改前同时回合支返回 `[1, 2, 229]` ⇒ 改后 `players=[229]` / `soldiers=[230]` / `order=[229]`
- **档位**：观测（指令 + 调用者集合 + 正/反两条对照 + 运行探针）；「读路径不换」= 有意保留的已知差

## 165. 待开火表（`data+0x48`）的登记半边：**不在 `request_update_function`，在 `set_state` 的两支里** —— T114 的前提被证伪，`src/game.rs` 一行未动

- **否证（本节最值钱）**：T114 的前提「登记待开火表要补 `request_update_function`、因此得动 `src/game.rs`」**断在第一环** —— `request_update_function`（x86 `0x475f50`，FDE `0x3c8` = 968 B / arm64 `0x4ac18c` 916 B，两架构同形）整条里**没有一处写**待开火表（`data+0x48/+0x50/+0x58`）。**登记根本不在那里。**
- **登记的真正位置（逐位）**：`set_state`（x86 `0x4780c0` / arm64 `0x4ae398`）里状态 = **2 `WaitingForFunctions`** 或 **4 `SynchronizingResults`** 时，把**整表 ← `TurnManager::get_current_turn_soldiers()`**（整表替换，旧缓冲区先 `__rust_dealloc`）。指令：`0x4780cc` 先落状态字节、`0x478103 lea rax,[r15+0x1f]` ⇒ tag `0x8000_0000_0000_001E` = **30 `GameStateInfo`**、`0x478111 call *[0x9bac80]=0x3d3530`（`add_event`）、`0x47811b cmp bpl,2`（③-a）/`0x478125 cmp eax,4`（③-b）/`0x47812a cmp eax,6`（③-c 状态 6 `EndingGame` 走另一段 = 胜负字节 `+0x11f`）。
- **另外两个写点（一并落码，逐位）**：`handle_function_points`（`0x4758b0`）**不是**「只做转发」（`src/game.rs:1135` 横幅那句是**错的**）—— 它按 `event.owner_id` **从表里摘人**，摘空就发 **38 `FunctionsCalculated`**；`report_fired_function`（arm64 `0x4ab5dc`）是 tag word `0x8000_0000_0000_0021` = **33 `FunctionFire`** 的**发射点** —— 摘这个士兵（若在表里），**无条件**广播一条 33。
- **这张表的全部写点（已定名）**：登记（整表替换）`set_state` `0x4780c0`/`0x4ae398`（闸门 状态 ∈ {2,4}）· 摘除（按玩家 retain）`request_fire_function` `0x4754c0`/`0x4ab6c8`（状态 == 2）· 摘除（按 owner、摘空发 38）`handle_function_points` `0x4758b0`/`0x4abad4`（状态 ∈ {3,4}）· 摘除（单个、发 33）`report_fired_function`（x86 未定名）/`0x4ab5dc`（**无闸门**）· 摘除（实体消失）`handle_entity_removed_event` `0x476a20`/`0x4acd44`（未展开）· 清空（清前逐条发 33）`fire_functions` `0x470eb0`/`0x4a7160`（状态置 3）。
- **由此得到的结构结论**：**原版没有任何 push/append** —— 这张表只在「换阶段」时被**整表替换**，然后被四处**摘除**、最后被**清空**。T114 说的「我方把提交收集放在 `graphwar_game_server`」**那是提交（函数文本），不是这张表**；两者关系是「`request_update_function` 写**函数表** / `set_state` 写**待开火表**」，**互不写对方的表**。
- **落码范围**：3 处，**全在 `src/graphwar_game_state_manager.rs` 的 `impl Match` 块** ⇒ 「接在 `Match` 上」满足，而 **`git diff src/game.rs` = 空**。
- **判据（落码前冻结，跑完没改口径）**：`fixtures/pending_fire_plan.txt` 的 **R1 取证 / R2 落码 / R3 单测 / R4 三轴门槛** + **C1–C4 正对照 / N1–N3 负对照**（`request_update_function` 的「没写这张表」是**负结论**，靠 N1 证明扫描器活着）。地址一律 ELF vaddr（Ghidra = 本文地址 `+ 0x100000`，**只加一次**）。
- **证据/主证据**：`fixtures/pending_fire_plan.txt` · `.reference/steam/2026-08-28/libgraphwarrust.so`（10 227 896 B）· `tools/addr_probe.py` · **跨架构互证** = `.reference/steam/android-2.0.60/libgraphwarrust.so`（14 979 192 B，**未 strip**）+ `tools/arm64_sym.py`（`OBJDUMP=llvm-objdump`）—— 这是一次能把被调者**全部定名**的关键：`GraphwarGameStateManager::*` 的真名和 `__rust_dealloc` / `GraphwarEventQueue::add_event` / `Vec::retain` 这些 std/框架单态化在 arm64 侧都有符号，**不用猜**。

## 166. F3「缺边界」23 条全量取证：落 5 条、18 条逐条写清不落的理由；顺带证出两条结构面并修掉 `parse_state` 一个真 bug

- **结论**：23 条里**落 5 条**、**18 条**逐条写清不落的理由。F3 **109 → 104**；口径 B **`348/438 = 79.5 %` → `353/438 = 80.6 %`**。
- **落了的 5 条（vaddr → 真名 → 落点，全部观测档）**：`0x4c5c00` / `0x4c5cb0` / `0x4c5d60` = `GraphwarSetupControl::connect_entry_buttons::{{closure}}` 的**三个单态化** → `src/graphwar_game_client.rs` 的 `add_soldier_request_event_a` / `remove_soldier_request_event_a` / `remove_player_request_event_a`（**一个模式吃下三行**）；`0x3d4fa0` = `GraphwarGameRecorder::subscribe_to_events::{{closure}}`（父 = `subscribe_to_events`）→ `src/graphwar_game_recorder.rs`；`0x463170` = `GraphwarTurnManager::set_end_of_turn_tick` → `src/graphwar_turn_manager.rs`。
- **两条结构面（顺带证出，观测）**：`Arc<Mutex<TurnData>>` 与 `Rc::new_cyclic_in` —— 由 `0x463170` 反推出 `TurnManager` 的**数据面**，同时收掉 `0x3d4fa0` 这条 `parent-missing`。
- **真 bug（已修）**：`parse_state` 一处实现错，已改并加单测（细节见原文 §166.4/§166.6）。
- **一次地址名归属的纠错**：`0x3d4fa0` 的 `parent-missing` 收口过程中发现原先把它的父/名归错了，就地改正（`AGENTS.md` §0.6）。
- **另 6 条不手写（不在 23 的可动面里）**：4 条 `na:gdext-glue`（`0x4e8f80`/`0x4e91d0`/`0x4e9380`/`0x4e9590`）+ 2 条 `na:std-mono`（`0x522070`/`0x5238c0`）—— 台账已裁、只**复核**不改判。
- **证据/档位**：`fixtures/f3_rest24_plan.txt`（预注册，先于动手）· `fixtures/` 内逐条台账 · 观测（逐指令 + 地址名归属）；18 条不落的理由逐条在原文。

## 167. F3「判不了」37 条（`hyb-miss` 19 + `noname` 18）的扩展证据轴：定名 8 条、2 条判成「非独立函数边界」、17 条判不了（逐条写清缺什么）

- **结论**：37 条 ⇒ **定名 8 条**（7 条 = `<模块>::_::__init::__inner_init`，gdext 宏产物、源码层无手写 `fn`；1 条 = **`MathFunction::simplify_recursive`**，**三轴交叉**见 §169）+ **2 条判成「非独立函数边界」并继承真名** + 27 条仍不可判拆开：**10 条**把 gdext 宏族钉死（族 = `__init::__inner_init` / `__register_methods` / `__register_constants`，**实例不可分**）+ **15 条**四份构建全无具名引用者（`R5a`）+ **2 条**唯一具名候选被尺寸闸门拒掉（`R5b`）。
- **2 条「非独立函数边界」（判据落地，重要）**：`0x4eb94b` / `0x4ebb68` **不是** `.eh_frame` FDE 起点，而是 `evaluate_token` / `evaluate_recursive` **函数体内的地址** ⇒ **不该按「我们要写一个函数」计数**。判据依据 = **`.eh_frame` 是编译器自己发的边界**（不是人划的）。
- **⚠️ 新轴：R0 `FDE 边界闸门`** —— 527 里**只有 4 条**不是 FDE 起点，其中 2 条已被独立符号锚豁免 ⇒ 闸门锐度 **523/527**，**不误伤**。这是本节新增的最有用的一条轴（本项目以前从没把「FDE 起点」当成函数边界的硬判据）。
- **为什么 17 条判不了（不是「再挖一挖就有」）**：它们在**四份构建**里都找不到一个具名函数引用它们引用的那组 `panic::Location`；缺的是「**能区分同一 Location 键下多个内联副本**」的不变式 —— 缺什么逐条写清（不给"大概是没时间"这种理由）。
- **主动对照（全部自己跑）**：P1 逐构建复现率 **android 0.974（0 假阳性）/ win 0.936（3 假阳性）/ win_old 0.433**；合并 R1/R2 **0.978（2 假阳性）**；P2/P3 过；N1/N2/N3 全过（`control` rc=0）。
- **计分（**0** —— 本节不改 `src/`，下面都是**预估不是读数**）**：`0x4ebbe0` 落码后口径 A **66.0 % → 66.2 %**、B（招牌）**79.5 % → 79.7 %**；若采纳新档 `na:ghidra-split`，口径 B **79.5 % → 79.8 %**（分母 438 → 436）。
- **证据/档位**：`fixtures/f3_unjudgeable_plan.txt` · `tools/f3_triage.py` · 三轴交叉/`.eh_frame` 判据 = 观测；17 条 = 未知（缺什么逐条写明）

## 168. 联机局「每局一次」的全部模块：`GraphwarGameClient::new`（`0x517690`）的 22 条 `add_module` 逐条定名 —— 20 型每局重建、回放局也有这 22 台

- **结论 ①（22 条全部定名）**：槽地址取 `graphwar_module_container::MODULES` 的 x86 `slots.add`；`::new` 一侧 **15 条**用 `panic::Location` 直接定名、**6 条**（`0x519690`/`0x5236e0`/`0x519ba0`/`0x5186c0`/`0x3f10a0`/`0x519100`）与该模块文档里**已单独取证过的 `new` 地址**逐条吻合（两来源互证），第 22 条 `LocalPlayerManager` 的 `new` **是内联的**（3 条 `subscribe` 在 `0x517690` 体内 `0x5179d4`/`0x517a27`/…）。
- **结论 ②（每局重建的判据与结论）**：**20 型需要且已落** · **1 型需要但落不了**（`GraphwarGameStateManager`）· **1 型不需要**（`GraphwarClientConnectionHandler`，我方是 unit 标记、没有状态）。**判据四条**：原版注册（地址）+ `::new` 订阅集 + 我方有没有写者（grep）+ 装配时有没有演示残留（`root_wiring.rs` 行号）。落地 `src/_scaffold/play_flow_class.rs`（含 3 条单测）。
- **结论 ③（回放局也有这 22 台，观测）**：`start_client_to_replay`（`0x514f20`）在 `0x514f6f` 就是 `call [GOT 0x9bc458]` → `0x517690`（槽 addend **逐位**对上）⇒ 回放局 = **另一台客户端 = 另一套 22 台**（含 `TurnManager`）。
- **结论 ④（我方回放泵不写容器，观测）**：`_apply_replay_events` / `_realize_replay_state` 直接读 `GwReplayDriver` 改界面，回放事件**从不经过** `GwNetEvents` / `dispatch`（`client/src/screens/play_screen.gd:2730`/`:2750`）。
- **否证（任务前提）**：「联机读路径走顺序支还是同时支」**不是二选一** —— 冻结语料 **401 份**里 **390 份**有 `TurnModeInfo`，按「最后一条胜出」**顺序 299 / 同时 91**（逐条计数 660 / 168）⇒ **两种都在真实对局里出现**。
- **结论 ⑤（界面读的不是那两个 getter，观测 + 负结论带正对照）**：`get_current_turn_players`（`0x4627c0`）在全 `.text` **`call rel32` 为 0**，唯一接触点是 turn_manager 自己的包装 `0x463340`；`get_current_turn_soldiers`（`0x4628d0`）同理（包装 `0x463460`）。**渲染侧读的是 `is_on_turn`（`0x462b50`，唯一 `call rel32` 调用点 `0x4b31ac` ∈ `EntityDrawer::draw`）**，而 `is_on_turn` 体内 = `∈ get_current_turn_soldiers() ∧/∨ ∈ get_current_turn_players()`（两支都覆盖）。⚠️ 后续 §172 修正了这条的**外延**（包裝本身有 11 个真实读者），结论本身不变。
- **证据**：`fixtures/per_match_modules.tsv` · `src/graphwar_module_container.rs`（`MODULES` 表）· `fixtures/per_match_plan.txt` · 冻结语料 `.reference/replays/gw2-replays-snapshot/replays`（**401 份**；目录 403 条目 = 401 + `MANIFEST.tsv` + `SHA256SUMS`，**先把新样本另开目录**）
- **档位**：观测（指令 + 重定位 addend + 源码逐行 + 语料计数）；「落不了」的 1 型理由见原文 §168.5.3

## 169. `0x4ebbe0` = `MathFunction::simplify_recursive` 的值级对拍：**104/104 条逐位** + 落码；生态结论 = AI 进化器专用，玩家的解析/求值路径不调它

- **结论**：`0x4ebbe0` = **`MathFunction::simplify_recursive`**；值级对拍 **104 条全中、0 条 BLOCKED**，判据四条 = token 数 / 每个 token 的 `tag` / 每个 token 的 **`value.to_bits()`（逐位）** / 消费计数 `idx` ⇒ **行为档升到逐位**。折叠确实发生：**71 条**折成单个 `CONST` · **26 条**原样返回 · **7 条**部分折叠（外层不折但子式已折）。
- **输入集（预注册分组，条数）**：A 空/单 token 10 · B 纯常量二元 10 · C 一元全 9 算子 12 · D 嵌套常量 12 · E 含变量 10 · F 括号 6 · G `POW` 整数/负/分数 10 · H 边界 NaN/inf/极大极小/次正规 15 · I 不完整流 6 · J 真解析器产出 10 · K 结构面 3。
- **落码**：`src/math_function.rs` 的 `MathFunction::evaluate_token`（`0x4eb920`）+ `MathFunction::simplify_recursive`（**`0x4ebbe0`**）+ `is_unary_tag`/`is_leaf_tag`（两条机器码立即数）+ 7 条单测。
- **档位纪律（名字与行为分开报）**：**名字档位没变，仍是观测** —— §167 的 R1 三构建共识是名字的唯一来源；只把**行为**档升到**逐位**。
- **生态结论（观测）**：它是 **AI 进化器专用**，**玩家的解析/求值路径不调它** ⇒ 别把它当成"玩家侧表达式化简"。
- **我方**没有等价实现（与 T79 判断一致，机扫见原文 §169.5）；反倒发现 **`src/lib.rs:114` 一句过期注释**（把折叠挂在 `0x4eb830`）—— **只报告不改**（`src/lib.rs` 是禁区）。这条过期注释的源头是 **T79 的证伪**：`0x4eb830` 是 `remove_offset`、真折叠在 `0x4ebbe0`。
- **读数**：F3 **104 → 103**；口径 B **`353/438 = 80.6 %` → `354/438 = 80.8 %`**。
- **证据**：`fixtures/simplify_truth_plan.txt`（预注册）· `fixtures/simplify_truth.tsv`（104 条输入/期望）· 值级真值来源同 §156（Linux x86-64 真机器码在 unicorn 下执行，**不是 `cargo test` 自证**）

## 170. F3「判不了」37 条的裁决与代价：R5a 是**工具假阴性**、26/27 条拿到实例级名字、R8 轴被负对照否决；**不动任何口径读数**

- **否证（本节最值钱）**：T121 的 `R5a`「15 条在四份构建里全无具名引用者」**不成立** —— 它是**工具假阴性**：`sym_match.parse_name` 只解 `graphwarrust::…` 三种形态，而 `core::slice::sort::*` / `std::thread::local::LocalKey::with` / `alloc::vec::Vec::retain` 这些名字**在符号表里一直都在**，只是进不了 `World.raw`（例：android `0x3960f0` 的符号原文 = `_ZN4core5slice4sort6shared9smallsort12sort4_stable17h86d88d0e7553a624E`）。
- **27 条裁决**：`R4` **10 条** → `na:gdext-glue`（实例级名 = `<模块>::_::__init::__inner_init`，相似度 best 0.897–0.952）· `R5a` **15 条** → **12 条 `na:std-mono` 且逐条定到具体 std 函数**（`sort4_stable`/`insertion_sort_shift_left`/`small_sort_general_with_scratch`/`median3_rec`/`drift::sort`/`quicksort` **各 2 条**）+ `LocalKey<T>::with` + `Vec::from_iter` + **1 条留 unknown**（`0x3caa20`）· `R5b` **2 条** → `na:gdext-glue`（实例级名 = `godot_core::private…`）。⇒ **26/27 条拿到实例级非源码名字**，`0x4ebbe0` **可判了**（`simplify_recursive`，两轴交叉，见 §169）。
- **三条新证据轴**：**R7 全符号名轴**（把 std/engine 名字补回视野）· **R8 键组闭包轴**（族级判定，**被 N2 正/负对照否决 ⇒ 只作旁证，不进判决**）· **R9 同 ISA 函数体序列对齐**（**唯一进判决的定名轴**，**正对照 42/42、负对照 0/200**）。
- **R9 判据（可复跑）**：在**同名键的具名引用者**里，与目标**同 ISA（x86-64）**且**助记符序列相似度 best ≥ 0.85**、**与 best 差 < 0.15 的近邻同名**（允许同名不同实例并列）、且最佳匹配**不是编译器 trampoline**；结论名落在 std / engine / 宏产物族 ⇒ **源码层没有这个手写 `fn`**。
- **动分母了吗：没有** —— 这 27 条**本来就已经是 `na:*`**（T82 台账 10 + 15 + 2）⇒ 裁决**不改变任何口径读数**。唯一会减分母的是 `R0` 两条 → 新档 `na:ghidra-split`（**预估** B 分母 438 → 436 ⇒ 81.0 %，**待 lead 批**，是预估不是读数）。
- **两条任务书前提被证伪**：① 「R4 10 条若划 na ⇒ B 分母 438 → 428」**不成立** —— 这 27 条**早在 na 台账里、不占 438**；② T121 的「缺的轴 = 区分同一 Location 键下多个内联副本的不变式，源码里没有、构建之间也不保值」**不成立** —— **轴是有的（R9）**，只是需要**同 ISA** 且**有对照组**（T121 当时把 R9 降级为旁证是对的，现在找到了对照组 P4）。
- **证据/档位**：`fixtures/f3_na_accept_plan.txt` · `tools/arm64_sym.py` / `readelf -sW` 原文 · 观测（族 + 实例）；1 条 unknown 写清缺什么

## 171. F3「缺函数边界」剩 18 条的处置：落 2 条、16 条写清理由；两条 N4 边界定性为「Ghidra 起点切在指令中间／循环头」，并踩出避开一个 **P1 假抬**陷阱

- **结论**：18 条里**落 2 条**（`MathFunction::remove_offset`、`MathFunction::to_string_recursive`），**16 条**逐条写清不落的理由。两条 `N4` 边界定性为「**Ghidra 起点切在指令中间**」／「**Ghidra 起点切在循环头**」—— 不是真的缺函数。F3 **104 → 102**；口径 B **`353/438 = 80.6 %` → `355/438 = 81.1 %`**。
- **必须报两个数（口径偏差，先写清）**：18 条里 **6 条不进招牌口径 B 的分母**（`na:gdext-glue` 4 条 + `na:std-mono` 2 条，T82 人工裁决，**无权改台账**）⇒ 「缺边界 18 → ?」= **raw 18 → 16**、**可计分面 12 → 10**。
- **⚠️ P1 假抬陷阱（判据，必须记住）**：`impl MathFunction` 的构造函数**刻意不叫 `new`**，叫 `from_tokens` —— 因为**原版真名 `MathFunction::new` 是另一行**（`0x4ed670`，我方对应物是自由函数 `parse`），而 **P1 判据是「同名 + 同 impl 类型」**：若这里出现 `fn new`，`0x4ed670` 那一行会**从 F2 假抬成 F1**。这条已写在代码注释里。
- **`remove_offset`（`0x4eb830`）**：真函数，用 `analysis/gwemu.py` **直调** vs 我方算法的 Python 等价物，`random.seed(20261129)`、去掉首 token 不是 `ADD`/`SUB` 的平凡例后 **cases = 85、diffs = 0** ⇒ 控制流（三层判据 + 两层剥 + 循环条件）**逐例一致**，不是「照着一张表写对 6 个例子」。
- **`to_string_recursive`（`0x4eccb3`）：行为早就落码了，补的是名字与边界** —— 我方 `src/math_function/to_text.rs` 的私有 `emit` 就是 `0x4ec160` 的**逐位对拍**实现（`fixtures/to_text.tsv`，unicorn 直调真函数逐例验证；连「默认分支 panic 的 Location = `src/math_function.rs:285:28`」都对上），补的是原版**名字 + 接收者 + 签名**摆回来：`MathFunction::to_string_recursive(&self, out: &mut String, pos: &mut usize)`。
- **落码后 F 档只动两行**：两行各自 `F3/named-miss` → `F1/pinned/name/ok`，**其余 525 行一个档位都没动**（P2/P1 假抬没有发生）。
- **证据**：`fixtures/f3_heavy3_list.tsv`（18 行，**全量不是抽样**）· `fixtures/f3_heavy3_plan.txt`（预注册，先于任何源码改动）· `tools/addr_probe.py fde <vaddr>`（30 秒可复算出 18 行 FDE 大小，与 T119 §166.1 的 23 条快照**逐条相同**）· `fixtures/to_text.tsv`

## 172. 渲染侧回合判据换源：`is_on_turn`（`0x462b50`）的逐指令语义 + **T120「界面根本不读那两个 getter」被证伪**

- **结论 ①（`is_on_turn` 的真值语义，观测逐指令）**：**`id ∈ get_current_turn_soldiers() ∪ get_current_turn_players()`** —— 先 soldiers（`0x462b64`/`0x462b85`）后 players（`0x462bac`/`0x462bd5`）**短路**；**比较是严格 `==`**（`0x462b85`/`0x462bd5` 的 `cmp dword …` + `jne` 回循环头）⇒ **既不是 `>=` 也不是 `>`**；循环上界 = `len×4`（`0x462b78 shl rax,2` + `0x462b80 cmp`，**无 off-by-one**）；两支都不中 `0x462bfe xor ebx,ebx` 返回 0。
- **否证（T120 的前提）**：「界面**根本不读**这两个 getter」**不成立**。**成立的那一半**：内层 `GraphwarTurnData::get_current_turn_players`（`0x4627c0`）/`…_soldiers`（`0x4628d0`）的 `call rel32` 确实是 **0 / 0**（唯一读者是 wrapper 自己 + 一个函数指针槽）。**不成立的那一半**：**两个 wrapper 的读者是 4 / 7 条 `call rel32` = 11 个真实读者**，含 `GraphwarPlayScreenControl::process`（`0x3dd357`）、`GraphwarDrawUtil::get_team_overview`（`0x4be7f1`）、`GraphwarFunctionInput::process`（`0x4fd…`）。
- **我方现在的判据（观测，源码逐行）**：**渲染环** = `play_screen.gd::_sync_entities()` 自己挑 —— 回放 = **所有活着的士兵**、联机/本地 = **单个** `_active_soldier_idx`（本地轮转的 `first_shooter`，**不是**服务端的射手）；且 `EntityDrawer::gate_attach` 在 `client/src/**` **命中 0 次**、`pos_manager` 表**也没有写者** ⇒ **门即使接上也不生效**。**HUD** = `_apply_online_turn()` 读线上载荷 `room["turn"]`；**开火闸** = `_online_can_fire()` 比对 `_online_turn_player`。
- **同时回合样本（观测，可复跑）**：冻结语料 **401 份**四口径 —— `S-1 last` **顺序 299 / 同时 91**（与 T120 **逐份吻合**）· `S-3 first` 322/68 · `S-2 any_sim` 100 · `S-4`（同时区间内 `TurnInfo` 且当时活士兵 ≥2）**61 份**。**标准样本 = `1782642582`**（同时回合；玩家 `153654`/`153429`，士兵 4 具；两轮公告把每人的当前士兵换一次）→ `fixtures/isonturn_samples.tsv`。
- **换源落码状态（诚实登记）**：**Rust 一侧落了、客户端那一处没落**。落的：`src/entity_drawer.rs` 的 **`prep` 代偿路径**也走门（`gate_source = "managers/prep"`）、`src/_scaffold/play_flow_class.rs` 加 `online_on_turn()` + **2 条单测**（输入 = 两份真回放的事件序列）。**没落的**：`play_screen.gd` 的环集合换成「候选全给门外加 attach」—— 它会让 `client/tools/play_flow_check.gd` 的两条 tripwire 断言变红（`1979 → 1977 passed / 2 failed`），而那个文件**不在写范围** ⇒ **回滚**，改法逐行写在原文 §172.7.1（后续 §177 解掉了这个回滚理由）。
- **档位**：① 观测（逐指令）；② 观测（源码逐行 + 语料计数）；「门接上不生效」= 观测（grep 0 命中 + 无写者，负结论带正对照）
- **证据**：`fixtures/isonturn_samples.tsv` · `fixtures/isonturn_plan.txt` · 冻结语料 `.reference/replays/gw2-replays-snapshot/replays`（**401 份**；**不许把新样本混进快照**）

## 173. `graphwar_event.rs` 两条手写方法的函数体落码 + 74 个载荷结构体 `#[derive]` 化；真帧 + 回放帧 `deserialize→serialize` **全部逐字节相同**

- **结论 ①（`serialize`，304 B）**：体就是 **`serde_json::to_vec(self)` 一句话**。判据是**库源码行号**、不是「形态像」：`0x469498 mov w0,#0x80` 的 `128` = `serde_json-1.0.154/src/ser.rs:2213` 里 `to_vec` 体内的 `Vec::with_capacity(128)`；失败臂 drop 的 40 字节堆对象 = `error.rs:230-241` 的 `ErrorImpl{code: ErrorCode, line, column}`（`ErrorCode::Message(Box<str>)` = 0 释放 `(ptr,len)`、`ErrorCode::Io(io::Error)` = 1 drop `io::Error`、再 `dealloc(_,40,8)`，**三个分支逐条对上**）。
- **签名（观测）**：`Result<Vec<u8>, serde_json::Error>` —— sret 只 **24 字节**（`Vec` 就 24）、错误是 8 字节 `Box<ErrorImpl>` ⇒ **靠 `Vec` 指针 niche 压成 24**；调用者 `GraphwarStreamBuffer::write_event`（`0x45c818`）在 `0x45c844` 正是拿首字与 niche 值 `cmp` 判 Err（arm64 全 `.text` 扫 `bl` 得**唯一**调用点 `0x45c83c`）。
- **结论 ②（`deserialize`，540 B 的失败路径）**：两条臂 —— `str::from_utf8` Err → **:1154**、`serde_json::from_str` Err → **:1149**；每条都是 `chrono::Utc::now()` → `format!` → `print!`（**`std::io::stdio::_print` = stdout，不是 stderr**）→ 返回错误。**新增**：内层 `{}` 打的是**输入**不是错误原因（UTF-8 臂 `{:?}` 打 `&[u8]`、JSON 臂 `{}` 打 `&str`）。
- **错误类型（**推断**，写明理由）**：两条臂**只写判别值、payload 区一个字节不写** ⇒ 错误载荷是 **ZST**；`Result<GraphwarEvent, ()>` 与 `Option<GraphwarEvent>` 在机器码上**完全不可区分**（都是 72 B + niche `0x…004a`）⇒ 源码取前者，**这一条只能是推断**。
- **`chrono` 到底要不要（观测）**：**要，但只在时间戳上** —— `0x4691dc` / `0x469298` 两次 `bl chrono::offset::utc::Utc::now`，用途是两条失败日志的 `[{}]` 实参（`Display`）；**不在任何字段类型里**（74 个载荷结构体**一个时间字段都没有**：114 个字段的类型是 `i64`/`String`/`f64`/`bool`/`Option<…>`/`u8`/颜色/`GameInfo`/5 个枚举）。
- **逐字节对拍读数**：**1717 条官服真帧 + 103183 条回放事件帧**，`deserialize`→`serialize` **全部逐字节相同**。
- **证据/档位**：`fixtures/event_serde_plan.txt` · `src/graphwar_event.rs` · 观测（逐指令 + 库源码行号 + fmt 函数指针）/ 推断（错误类型）

## 174. na 台账从「只审 F3」扩到**全 527 行**：F1 里 10 条 gdext 宏产物改判 `na:gdext-glue`（分子纠偏）+ 防复发机检 C1/C2/C3

- **结论**：na 台账覆盖面 **143 / 527（只审 F3，其余行的 `na` 列是缺省值）→ 527 / 527（一行不落）**；F1 里 **10 条是 gdext 宏产物**（7 条 `__inner_init` + 3 条 `?::_`）⇒ 改判 `na:gdext-glue`。F1 **356 → 346**、F3 **101 → 111**、`n_na`/`n_strong` **89/82 → 101/94**；另加 2 条已批准的 `na:ghidra-split`。
- **口径后果（分子纠偏，不是退步）**：口径 A `356/527 = 67.6 %` → **`346/527 = 65.7 %`**；口径 B（招牌）`356/438 = 81.3 %` → **`346/426 = 81.2 %`**（分母同口径剔 na）；**D_A `54.0 % → 52.5 %`**。
- **防复发机检 C1/C2/C3（**判据，逐条记下**；`--check` 下任一非 0 ⇒ `rc=2`；每次 `--stats`/`--control`/写盘前都打印）**：
  - **C1**：`F1` 档里 `na` 列是**缺省值**（台账没有这一行）的条数必须 = 0（`F2` 同口径另报）⇒ **触发条件**：有人新落码一条函数（F3→F1）但没在台账里给它 `real-missing`/`na:*` 裁决 ⇒ 立刻红。
  - **C2**：527 行里**没有显式台账行**的条数必须 = 0（并打印「台账缺/多」的具体地址）⇒ **触发条件**：`boundary_audit` 增行（新锚点/新模块）、台账没跟上 ⇒ 红。
  - **C3**：`F1` 且名字形态落在**宏族**（`macro_name_tags()`：匿名 `_` 段 / `::_::` / 末段 `__*` / `drop_in_place` / `__rust_*` / `vtable.shim`）且 `na` 不是 `na:*` 的条数必须 = 0 ⇒ **触发条件**：以后又冒出 `__register_constants` 之类被 P0/P1 指认成 F1 ⇒ 红。
  - **C3 的已知局限（必须一起记）**：`?::_` 家族被 C3 挡住，但**名字不带 `_` 段的宏产物**（例如不带匿名模块的 `#[func]` 分发壳）**C3 抓不到** —— 那要靠 **K3 体形态**（需要 capstone，本工具不做）。
- **证据/复跑**：`python3 tools/function_coverage.py --check` ⇒ `rc=0`（C1/C2/C3 + M1–M8 全过）· `tools/function_coverage.py` 新增 na 值域 + `na_ghidra_split` + 全量台账读取 + M8 + N1b + C1/C2/C3 + na 正/负对照 · `fixtures/na_ledger_full_plan.txt`（预注册，含正/负对照与期望影响）

## 175. F3「确证缺函数边界」最后 16 条的处置：落 3 条、13 条写清缺什么（T122 欠的三条「未定名被调者」全部定名）

- **结论**：16 条里**落 3 条**（`handle_new_connection_event` / `handle_connection_removed_event` / `setup_and_start_game` —— 两颗 T122 欠的格子**当场钉死**）、**13 条**逐条写清缺什么（含 T122 那三条「未定名被调者」**全部定名**）。缺边界 **16 → 13（可计分面 10 → 7）**；F3 **111 → 108**；口径 B **`346/426 = 81.2 %` → `349/426 = 81.9 %`**。
- **基线（本人复算 `tools/function_coverage.py --stats`）**：F1 **346** / F2 70 / F3 **111** / F4 0，分母 527；A `346/527 = 65.7 %`、**B（招牌）`346/426 = 81.2 %`**、B′ `346/433 = 79.9 %`、**M1_strict `267/527 = 50.7 %`**、**M1_1to1 `276/527 = 52.4 %`**、D_A `346/659 = 52.5 %`；F3 三组 = ①缺边界 **16** / ②判不了 36 / ③na 59。
- **两个必须一起报的面（口径）**：16 条里 **6 条不进可计分面** = 4 `na:gdext-glue`（`0x4e8f80`/`0x4e91d0`/`0x4e9380`/`0x4e9590`）+ 2 `na:std-mono`（`0x522070`/`0x5238c0`）；真正「缺格 ≤3 且证据齐」的只有 **`0x477140` 一条** ⇒ 这就是「可计分面 10 → 7」的来历。
- **判据（预注册，先于任何源码改动）**：`fixtures/f3_last16_plan.txt` = 16 条全量表（vaddr / 子类 / 真名 / FDE 范围 / 字节 / 锚点数 / na 判定）+ **L1–L4 落码判据** + P0–P3 优先级 + 三个数分开报的口径。
- **⚠️ 7 条已知陷阱设防（这份清单比本节任何数字都实用）**：**P2 假抬**（源码注释里写裸地址会被 `function_coverage.py` 抬成 F1，见 §140）· **`fn new`**（P1「同名 + 同 impl 类型」判据下会假抬，见 §171）· **共用 `CARGO_TARGET_DIR` 会让测试计数漂** · **`src/game.rs` 是禁区** · **撞 t129 就跳过**（同域并行 agent）· **不许动的文件清单** · **生成物只重跑不手改**（`docs/coverage-matrix.tsv` / `fixtures/function_coverage.tsv` / `fixtures/denom_outside.tsv`）。
- **证据/档位**：`fixtures/f3_last16_plan.txt` · `fixtures/f3_last16.tsv` · 观测（逐指令 + 名词定名）；13 条未落 = 未知（缺什么逐条写明）

## 176. 接 T115 遗留的 6 段（S7/S9/S10/S11/S12/S13 = 1 279 条 = 48.7 %）：S10 主循环全解，3 样逐位（158/158）

- **结论**：6 段里 **S10 主循环的循环不变量 / 迭代上界 / 早退条件全部解出**（**604 条指令 / 112 块 / 40 条回边 / 8 个内层循环 / 4 相 / 9 出边**）；落 **3 样逐位** = S10 内联 **SipHash-1-3** + S12+S13 的 **hashbrown 探测** + **C 相距离函数** ⇒ **158/158 值级对拍**。S7/S9/S11 **只落结构**并写清为什么不能对拍。
- **逐段（地址区间 / 指令数 / 做到什么 / 档位）**：**S7** `0x3c3a8b..0x3c3bc0` / 66 ⇒ 结构定性：`n×32` 字节整段 append + 两次 refcount 递减 + 闸分流（观测，无值级）· **S9** `0x3c3c50..0x3c3cd0` / 20 ⇒ 定性：`config+0x3a == 0` 旁路 = **换一组来源**重绑表 B/hasher/终点后直接进主循环；**并查出段首 48 B 是内联数据、不是指令** · **S10** `0x3c3cd0..0x3c4848` / **604** ⇒ 循环全解 + 3 处逐位落码（**逐位** 3 处 + 观测 结构）· **S11** `0x3c4848..0x3c4940` / 40 ⇒ 元素 = **32 B**（`shl 5` 机核）、闸 = **无符号 ≥ 2**、<2 那条腿先 `Lazy` 初始化再进 S12 · **S12** `0x3c4940..0x3c4a50` / 67 ⇒ **= hashbrown `find` 探测层**，元素 4 B ⇒ **`HashSet<u32>` 形态**，与 S13 **逐条同形**（机核 K2）· **S13** 同上形态，与落码那部分合并计数。
- **为什么要分「逐位」与「只落结构」**：S7/S9/S11 的输入不可隔离（依赖外部状态/惰性初始化），**没有可对拍的输入-输出对** ⇒ 按 `AGENTS.md` §0.3 不能标逐位；这一点已写进各自的"为什么不能对拍"。
- **证据**：`fixtures/shotsolver_rest_plan.txt`（预注册）· `fixtures/shotsolver_segments.tsv`（段表与不变量表）· `tools/crossarch_emu.py`（值级对拍，同 §156）
- **读数**：F3 **111 不动**（没有函数边界进出，只加深了三条内部的证据档）；口径 A `346/527`、B `346/426` 不变。

## 177. 解掉 T124 的回滚理由：`play_flow_check` 的 tripwire 清单去掉 `gate_attach`（**过期近似**；断言 189 → 189 一条没删）+ 落客户端 6 行

- **结论 ①（T124 的诊断逐字复现）**：只把那 6 行打进 `play_screen.gd`、**不动**扫描清单 ⇒ headless 14 脚本 **1977 passed / 2 failed**（`play_flow` 232/2，断言总数 234 不变），两条 FAIL 文案与 §172.1 E3 一字不差。复核完 `git checkout` 回滚，一行不留。
- **结论 ②（扫描清单只删一个元素）**：`_scan_src_symbols(["pos_set_position(", "kernel_push_position", "gate_attach"])` → **去掉 `gate_attach`** 两个元素版，另加注释说明**为什么 `gate_attach` 不是位置表生产者**（它是**门**，不是 `pos_manager` 的写者 ⇒ 原来那条 tripwire 是**过期近似**）。
- **结论 ③（断言没被删，闸也没被拆）**：`ok(` 出现次数 **189 → 189**；`play_flow` passed **234 → 234**；14 脚本合计 **1979 → 1979**。**负对照**：临时往 `client/src/**` 塞一个 `pos_set_position(` ⇒ 两条 tripwire **同时变红**（1977/2，命中 `[…:pos_set_position(]`），随后抹掉 ⇒ **证明闸没被拆**。
- **结论 ④（客户端 6 行，观测）**：联机局（**非回放**）先 `gate_attach()`，候选 = **所有活着的可画士兵**，画哪几道**交给 Rust 门**（`get_alive ∧ is_on_turn`，`gate_source = "managers/prep"`）；**回放支 / 本地局支一行未动**；`gate_attach()` 失败 ⇒ `ring_gated = false` ⇒ **旧路径（回退口，与改前逐字相同）**。
- **结论 ⑤（同时回合样本上的读数）**：标准样本 **`1782642582`**（2 玩家 / 4 士兵）⇒ **我方 2 道环（原版也是 2 道）**，环的实体 id = `{153430, 153655}` = **公告那两具**；第 2 轮公告换人 ⇒ 环跟着换成 `{153431, 153656}`；切顺序支 ⇒ **1 道**（且是公告的那具）；`gate_detach()` ⇒ 回落 4 道（改前行为）。**改前对照：只有 1 道，而且画在 `153430` 上 —— 那不是服务端公告的射手（公告是 `153655`）** —— 即「画面看起来有环」但**环在错的实体上**，这是只数环数会漏掉的差异。
- **证据/档位**：`client/tools/play_flow_check.gd` · `client/src/screens/play_screen.gd` · 观测（headless 实跑 + 负对照 + 临时探针 15/15）；**探针不入库**

## 178. `docs/guide/` 的证据档欠账全量盘点：226 处 `[推断]`/`[未知]` 建账 → 升档 48 条、127 条就地写清缺什么

- **结论**：`docs/guide/` 以前只被**单向**审过（§111 把 `[逐位]` **收紧降档**、§120 把 50 条 `[推断]` 补证据抽样**升档**），**「`[推断]` 里有多少其实仓库早就有物证」从没全量盘过**。把 **226 处**（`[推断]` 139 + `[未知]` 87）**一条不落建账**：**升档 48 条**（A 类 38 + 新取证 10）· **127 条 C 类保持原档并就地写清缺什么** · **10 条 B 类写死取证命令留待下一轮** · **41 条元引用不参与分母**。
- **四档读数（9 章正文口径）**：`[逐位]` **61 → 94** · `[观测]` **536 → 553** · `[推断]` **128 → 100** · `[未知]` **81 → 74**。
- **本节红线与一个必须分开报的数**：**不许把推断装成结论** ⇒ 所有读数带复跑命令；且 **升档条数（48）与 `[推断]` 减少条数（28）是两个不同的数，不许混报**（原因：升档里有一部分来自 `[未知]`，也有一部分 A 类是原地补证据不动档位）。
- **A/B/C/M 四类处置**（判据）：A = 仓库已有物证 ⇒ 升档；B = 有明确取证路径但没有物证 ⇒ 写死取证命令留待下一轮；C = 确实没有证据 ⇒ 保持原档 + 就地写清缺什么；M = 元引用（讲"证据档怎么标"本身）⇒ 不参与分母。
- **证据**：`docs/guide/*.md`（8 章 + bot 单篇）· `docs/21-guide-manual.md`（元文档/矛盾台账）· `fixtures/guide_debt.tsv`（226 处逐条）· `wc -l docs/guide/*.md` 现算（**行数别写死**）

## 179. 真类型 `GraphwarGameStateManager` 立型方案：判据三条腿 + 迁移边界 24/44 + 审计发现 `M1_strict` 是**混合口径**

- **结论**：立型方案 = **A 方式**（`pub struct Match` → `pub struct GraphwarGameStateManager`，另加 `pub type Match = GraphwarGameStateManager;` 兼容，4 个 `impl Match {` 头改真名）⇒ **改 6 行、逻辑 0 行改动、216 处 `Match`（15 个文件）零改动**；**否决 B**（内嵌 + 转发：要改 21 个方法体或造 21 个转发空壳 = 双份实现 + 新造原版边界）；**明令禁止 A0**（只加 `type` 别名、结构体仍叫 `Match`，只改 impl 头）。两口径实测模拟：**`M1_strict` 267 → 288**、`M1_1to1` **279 不动**。**零源码改动。**
- **⚠️ A0 为什么是红灯（本机实测）**：`struct A; type B = A; impl B { fn f(&self){} }` 用 `rustc --edition 2021` **rc=0 编过** —— rustc 允许对「指向本 crate 具名类型的别名」写 inherent impl ⇒ A0 能"骗过"编译器和我方台账，但**类型还是那个 `Match`**。
- **判据三条腿（缺一不搬）**：**L1** 符号表真名的 impl 归属（`graphwar_game_state_manager[.rs]::GraphwarGameStateManager::<name>`，33 行全部命中）；**L2** `panic::Location` 的原版文件（`fixtures/boundary_audit.tsv` 的 `loc_main_file = src/graphwar_game_state_manager.rs`，33 行全部 ✓）；**L3** ABI 的 `self`（首参 `%rdi` = `self`、体内 `[rdi+0x??]`、`add_event` 走 slot `0x9bac80` → `0x3d3530`；已有三条**指令级**样本 `set_lock 0x477fa0` / `set_name 0x478010` / `set_state 0x4780c0`，其余靠 `docs/14` §11 字段偏移表）。
- **反向排除 R1–R4（判据的另一半）**：R1 名字段是 `GraphwarGameState` / `GraphwarGameResult`（**另两个类型**）不并进来；R2 `Location` 主文件不是 GSM 的不搬（先例 `0x4c1ae0` 投 `graphwar_texture_loader.rs:145:47`）；R3 只在 `_scaffold` 有实现的不算；**R4 为了抬指标而挂的，一律不挂**。
- **迁移边界 24 / 44**：本模块 33 行 = **21 `renamed`**（全在 `impl Match`）+ 10 `ok` + 1 F2 + 1 F3；32 条有落点：31 在 `impl Match`、**1 条在 `impl EntityDrawer`**（`0x476730 request_turn_mode_change`，`src/entity_drawer.rs:2690` = **第二处挂错类型**，跨模块 ⇒ 只登记）。`impl Match` 4 块共 **68 个 fn**（`game.rs:821` 43 / GSM `:290` 7 / `:563` 9 / `:1098` 9）⇒ **24 个能对上**（21 + `set_lock`/`set_name`/`set_turn_limit`）、**44 个对不上**（`fire`/`fire_batch`/`register_player`/`with_ai`/`turns`/`life`/`tick`/`kill_target`…）= **我方自造驱动 API**：527 分母里没有对应行 ⇒ **不产生也不消耗分数**，但**改名后会被读成「原版方法」** ⇒ 必须在源码加横幅 + `docs/02` §17.4 登记。
- **否证（任务书前提）**：「差额那 12 条是函数做了但**挂错类型**」**不成立** —— `M1_strict` 与 `M1_1to1` 的差 12 是 **R5（同名同类型）与 R6（不共用我方函数）两个独立敏感度的读数差**，**两口径不嵌套**，与类型无关；真正挂错类型的本模块 F1 = **21 条**，而 `impl EntityDrawer` 那条（`0x476730`）**根本没被 `M1_strict` 扣分**。
- **指标定义审计（本节最重要的口径发现）**：**`M1_strict` 是混合口径** —— 53 条 `pin=addr` 行里 **35 条 impl 类型其实对不上**（判据只看名字/地址、不看 impl 类型归属）（`M1_tight` 的收口见 §180、逐行审计见 §181）。
- **证据**：`fixtures/gsm_type_plan.txt`（预注册 360 行，先于任何 `src/` 改动）· `fixtures/na_ledger_full.tsv`（35 行带该前缀）· `tools/function_coverage.py --stats`

## 180. calibre 收口：修 `M1_strict` 的 `addr` 宽松判定（267 → 229）+ 立真类型 `GraphwarGameStateManager`（229 → 260）；`M1_tight` 与 `M1_strict` 收敛为同一判据

- **结论**：两步走 —— **A 先把读数往下压**、**B 再把真缺口补上**。最终四个数：`F1` **349**（不动）· **`M1_strict` 260** · **`M1_tight` 260** · `M1_1to1` **279**。
- **A（判据纠偏，往下压 38 行）**：`tools/function_coverage.py` 对 `pin=addr` 的行从前**只判「住在某个 `impl` 块里」就记 `ok`、从不比类型** —— 实测 **38 条**（**不是 §179 写的 35**）类型根本对不上却算「类型核对通过」；修成**真比类型**后 **`M1_strict` 267 → 229**。
- **B（照 §179 的 A 方案落地）**：`pub struct Match` → `pub struct GraphwarGameStateManager` + 兼容别名 `pub type Match = GraphwarGameStateManager;` ⇒ **逻辑 0 行、调用点 0 改动**；**21 条 `renamed` 变 `ok`**，另 **10 条** `pin=addr` 行的 impl 属主也**顺带对上** ⇒ **`M1_strict` 229 → 260**。
- **口径收敛（本节对指标的定义性修改）**：`M1_tight` 与 `M1_strict` **收敛为同一判据** —— 两者不再代表两种宽严，而是一条「真比 impl 类型归属」的判据；引用旧读数时必须说明它出自哪一侧（§179 的模拟值 288 / §181 的 `M1_tight=182` 都是**改前**的不同口径）。
- **档位**：观测（读数由 `tools/function_coverage.py --stats` 产出，跑完可用同一命令复算）
- **证据/复跑**：`python3 tools/function_coverage.py --stats` · `fixtures/function_coverage.tsv` · `fixtures/calibre_tight_plan.txt` · `src/graphwar_game_state_manager.rs`（结构体改名 + 别名）

## 181. `impl` 类型归属审计：`pin=addr` 的 53 行逐条判「该搬 17 / 不该搬 24 / 判不了 0 / 假抬 12」；`M1_tight=182` 这个口径本身系统性偏低 47 行

- **结论**：`pin=addr` 的 **53 行**（= 35 `ok` + 18 `ok-free`）逐条判 ⇒ **该搬 17 · 不该搬 24 · 判不了 0 · 假抬 12**；**「挂错类型」只覆盖 17 行**，另 **12 行根本不是类型问题**（是 `F1` 本身站不住）。顺带查出 **`M1_tight = 182` 这个口径系统性偏低 47 行**。
- **否证（任务书前提，两个「35」混用）**：① 「宽松判定只影响 `pin=addr` 的行」**✓** —— `pin=name`/`name-other` 在 `_match()` 里本来就要求 `f.impl_type == exp_type`（`function_coverage.py:1066`）⇒ 不受影响；② 「判据 = F1 且落点有 `impl_type` 的行 ⇒ 35 条 ⇒ 这 35 条就是问题集合」**✗** —— 落点有 `impl_type` 的**确实 35 行**，但其中**类型错的只有 17 行**（15 行类型本来是对的 + 3 行名字是 `—`）；**另一个 18 行是自由函数落点，这 18 行全部类型错**；那 35 行里有 **3 行名字是 `—`**（`T_orig` 未知：`0x438880`/`0x444fd0`/`0x4500c0`） ⇒ **两个「35」被混用**（数对、集合不同）。
- **12 条「假抬」是什么（口径含义）**：它们不是「该搬而没搬」，而是**被当成 F1 有物证、但物证其实站不住** ⇒ 修类型归属不能救它们，要单独降档。这也解释了为什么「修宽松判定」只能挤掉 38 行、而 `M1_strict` 不会掉到 229 以下。
- **为什么 `M1_tight=182` 偏低**：它把「类型对不上」的行整块剔出分子，但其中相当一部分的**函数实现是对的、只是挂错 impl** ⇒ 用 `M1_tight` 报进度会**系统性低估**。已与 §180 收敛为同一判据。
- **档位/证据**：观测（`fixtures/function_coverage.tsv` + `tools/impl_audit.py`，基线 `bad05be`；53 行逐条裁决表在 fixture）· 复跑 `tools/impl_audit.py` + `tools/function_coverage.py --stats`

## 182. 分母外台账第二次刷新：12 条自校验失败全解（11 条判据冲突 + 1 条锚点漂移）、`real-missing` 10 → 4 条；锚点改运行时解析

- **结论**：重跑被自校验拒掉的「12 条」= **11 条「前置 verdict 应为 `real-missing`、实为 `implemented-alt`」+ 1 条锚点漂移**（`0x4693c0`）。**lead 先前口算的「10 条前置」实测是 11 条** —— `T107_MANUAL_NA` 那 13 条里 `0x4695ac` / `0x469c54` **仍判 `real-missing`** 所以过闸。`real-missing` **10 → 4 条**；**`X` 132 与 `D_A` 分母 659 不变**。
- **谁对（判据裁决）**：**T107 的 `na` 裁决对，重算的 `implemented-alt` 是假阳性** —— 11 条的 alt 命中**全部**落在 `src/graphwar_event.rs:1600`/`:1624`（`impl GraphwarEvent` 的手写 `serialize`/`deserialize`），而行本身的 serde impl 类型是 `EffectType`/`GameInfo`/`FunctionMode`/`TimeMode`/`AxisMode`/`GraphwarTeam`/`TurnMode`/`GraphwarColor`/`GraphwarGameState` ⇒ **跨模块裸名碰撞**。D1∧D2 在**冻结 `.symtab`** 上复算 **13/13 仍成立**。
- **改法（**不许删自校验**，只改比较逻辑）**：S1 从「前置必须 `real-missing`」改成「`real-missing` **或可证的碰撞**」，新增 **C-COLLIDE**（命中的 fn 必须**词法上在自己的 `impl` 块内** **且** impl 类型 ≠ 反解出的 serde impl 类型）⇒ **`na` 表 13 条一条没减、S2(D1)/S3(D2) 一道没删**，另有反面对照证明判据**非恒真**。
- **锚点漂移根治（判据升级）**：新增 **C-ANCHOR** —— 锚点不再是 `"path:line"` 字符串，而是**解析规格**（`("path","fn",<名>)` 或 `("path","marker",<hex>,<必需子串>)`），**每次运行从源码解析**，行号只写进台账、**不参与判定** ⇒ `0x4693c0` → `:1678`、`0x4becec` → `:100`、新增 2 条 → `:1624`/`:1600`。
- **`real-missing` 10 → 4 的逐条来历**：**6 条真落码 ⇒ `implemented`**（`0x3ab2bc`/`0x3deec8`/`0x3df07c`/`0x450020` 由工具自然判出；`0x4691a4`/`0x46947c` **撞工具的同名文件盲区** ⇒ 新增 `T137_MANUAL_IMPL`）；**4 条维持 `real-missing`**（`0x44fa48`/`0x4475fc`/`0x448160`/`0x4c378c`）。
- **准入闸**：台账已**接进 `merge_check` 四件套**（`--denom-outside --check-ledger`，只读、~11 s、幂等）；红了不是环境问题。
- **证据/复跑**：`.reference/venv/bin/python tools/global_triage.py --denom-outside --check-ledger` · `fixtures/denom_outside.tsv` · `fixtures/denom_refresh2_plan.txt` §4

## 183. F3「缺函数边界」最后 7 条真目标：落 1 条（`place_entity` `0x465a70` 整段落码）、6 条写清缺什么（两条 `parent-missing` 当场结案）

- **结论**：13 条「缺函数边界」里 **7 条真目标**（另 6 条 = 4 个 `na:gdext-glue` + 2 个 `na:std-mono`，人工裁决已定、按预注册 §1 不做）。7 条里**落 1 条**：`GraphwarLevelGenerator::place_entity`（**`0x465a70`，1 836 B**）**整段落码**，档位观测（F3 → F1）；**6 条全部有结论**。F3 **108 → 107**、缺边界 **13 → 12**，口径 B **`349/426 = 81.9 %` → `350/426 = 82.2 %`**。
- **两条 `parent-missing` 从「欠父边界 FDE 证据」升级为结案结论**：**父函数在原版不存在独立边界**（依据 = arm64 **未 strip** `.symtab` 里符号的**存在性**，不是 FDE 猜测）⇒ 不是「还没找到证据」，而是「这个边界本来就没有」。
- **更正一条旧常数读数（否证 T122）**：`0x19fbe8` 是 **`−14.375`** 不是 `+14.375`（符号错 —— 这类错误会直接翻掉几何方向）。
- **裁决 `clear_state` 的归属冲突**：两条记录抢同一个函数，定归属（逐条理由见原文）。
- **证据/档位**：`fixtures/f3_last6_plan.txt` · `fixtures/f3_last6.tsv`（7 条逐条 vaddr/字节/锚点/缺什么）· `tools/arm64_sym.py`（符号存在性判据）· 观测

## 184. 攻略手册第二轮：B 类剩 10 条全执行（**0 升档**，其中 2 条**证伪了原线索**）+ C3/C4 里 28 条（11 升档 / 6 拆半 / 11 留档）

- **结论**：**B 类剩 10 条全部执行、0 条升档**（9 条把「缺什么」写精确，**2 条把原线索证伪** —— 原以为能从已有物证升档，实测指向的是**另一件事**）；**C4 运行时观测 15 条 + C3 样本 13 条 = 28 条** ⇒ **11 条升档 / 6 条拆半**（现象升档、打法留推断）**/ 11 条留档**。
- **四档读数（9 章正文口径）**：**94 / 553 / 100 / 74 → 96 / 566 / 94 / 71**（逐位 / 观测 / 推断 / 未知）。
- **口径纪律**：升档只看**新拿到的物证**，不为凑数升档；「拆半」= 现象有证据、打法（玩家该怎么做）仍是推断 ⇒ 两半分开标档。
- **证据**：`docs/guide/*.md` · `docs/21-guide-manual.md`（元文档 / 矛盾台账）· `fixtures/guide_debt.tsv`（逐条欠账与取证命令）



## 185. T55 PR #1「证据层」部分合并：10 个 probe + 16 份可复跑真值落地，**本机（Linux）复跑 14/16 份**，其中数学真值 30 106 行有 18 422 行用 unicorn 直跑原版机器码逐行对上（2026-11-30，任务 `task-132` / 分支 `agent/pr1-evidence`）

**来源与判据。** PR #1（`origin/pr/1`，base master `7162747`）未整包合并（审核结论见 lead 的 2026-11-30 审核记录；它曾以 `docs/PR-1-REVIEW.md` 入过 master，随后被 `5e20699` revert，当前 master 上没有这份文件）。本任务只挑**证据层**，判据三条（**跑之前就预注册**在 `fixtures/pr1_evidence_absorb_plan.txt`）：来源可指（DLL sha256 `ab490af6…b69fb8` + RVA + 输入）/ 生成可指（有入库 probe 或机读 `(rva,bytes)` 锚）/ 本机能核（核不了就标未复跑）。结果：**收 10 份工具 + 16 份真值/静态锚 + 2 处文档，不收 74 份**（probe 单次 stdout 收据 3、手写汇总含自测条数 2、Windows 客户端运行时收据 69 —— 产生它们的 `client/**` 不在吸收域，且绑定 PR 作者本机现场）。

**关键前提：PR 的 8 个 probe 本机一个都跑不了**（全部 `ctypes.CDLL(原版 PE)`，`sys.platform != "win32"` 直接拒跑）。只搬真值不搬核对路径，它们就成了手抄汇总 ⇒ 随证据层落了 `tools/windows_pe_check.py`（PE32+ 解析 + unicorn x86-64 直跑原版机器码；**只读**），五个子命令 `dll` / `anchors` / `tables` / `versions` / `math`。

**复跑结果**（逐份命令与读数在 `fixtures/pr1_evidence_replay.tsv`，16 行一户一行）：

| 判据 | 命令 | 实测 |
|---|---|---|
| R1 标本指纹 | `sha256sum .reference/windows/graphwarrust-2.0.60.dll` | `ab490af6…b69fb8` = 全部夹具登记值 |
| R2 静态锚 | `python3 tools/windows_pe_check.py anchors` | **298 条 (rva/va, bytes) 锚逐字节全中，0 例外**；另 540 条只有 RVA 的锚全部落在文件字节上 |
| R3 数学真值 | `$PWD/.reference/venv/bin/python tools/windows_pe_check.py math` | 30 106 行 = **18 422 MATCH** + 3 834 x87 不可比 + 7 850 不可复跑；**diff 0 / exception 0** |
| R4 时序真值 | `python3 -I -X utf8 tools/windows_execution_timing_probe.py --static-only --original .reference/windows/graphwarrust-2.0.60.dll` | **rc=0**：98 条指令锚 + 区间 SHA256 + 146 项检查 + 8 条边界全 PASS |
| R5 三件表 | `python3 tools/windows_pe_check.py tables` | `windows_path.tsv` 前 8 列与既有 `fixtures/path.tsv` **224/224 行相同**；eval 70 行、simplify 104 行（9 列） |
| R6 依赖版本 | `python3 tools/windows_pe_check.py versions` | 6 个 `(file_offset, ascii)` **逐字节全中**；`openh264-0.6.1`、`minimp4` rev `f528d5d` 在 DLL 内存在 |

**两处精确化（不是「PR 错了」，是把它的说法落成可核事实）。**
① `tan`(RVA `0x1374bd0`) 与 `log10`(`0x1374b78`) **不是这个 DLL 的实现**，两条入口只有一条 `jmp qword ptr [IAT]`，目标是 `msvcrt.dll!tan`(槽 `0x19c21b0`) / `!log10`(槽 `0x19c2128`) ⇒ 真值里这 **7 850 行是 msvcrt 的输出**，本机不可能靠执行 DLL 字节复现（PR 的 `docs/WINDOWS-OPEN-STATUS.md` 原本就写了「tan/log10 走 MSVCRT 路径」，本轮给出 VA/RVA/槽/导入名）。
② 其余 5 个入口是 x87 实现（`fsin`/`fcos`/`fyl2x`/`f2xm1`/`fprem1`/`fscale`），unicorn 的超越单元与真硅片不逐位一致：19 152 行走过 x87，其中 15 318 行仍逐位相同、3 834 行不同 ⇒ 后者**既不算 MATCH 也不算 DIFF**、单列「不可比」。**非 x87 路径上的差异是 0**，没有解释不了的差异被藏起来。

**含本机绝对路径的 receipt 三档处置**：69 份运行时收据**一律不收**（无生成方式）；唯一「既收又含绝对路径」的 `fixtures/windows_normal_fitness_truth.json` 只删 `reproduce.argv[0]` 里的 `C:/Users/…/python.exe`（换成 `"python"` + 一行说明 + `interpreter_note`，**夹具正文一字未动**，`diff` 只有 3 行）；文档里 PR 作者的两个独立包目录改成「PR 作者本机的目录（本仓库没有这条路径）」。自查：16 份夹具 + 该文档 `grep -rn 'C:/Users'` = **0 命中**。

**两处文档。** ① `docs/WINDOWS-OPEN-STATUS.md` 收（它如实登记未 1:1 的范围），并**就地改三处会被读成比证据更硬的措辞**：「30 106 个值 0 差异」补三条边界（那是 Windows 上原版 vs PR 候选、候选未进 master、tan/log10 是 msvcrt）、效果的「逐位一致」补「本机未复跑」、自测条数补「§0.2 回归保护不是进度；PR 树实测 1985/2/2、master 基线 1875/0/1，不可比」；另加来源/适用范围横幅（那棵 Windows 树不在本仓库）、18 处悬空链接就地标注、文末加复跑状态表。② `docs/16-client.md` 那次**撤回**收录（本条落在该文件 §36 的「2026-11-29 更正」条里，旧编号是 36.5「发现 1」）：原文「原版这条 `connect` 在 4.x 上必然失败」+「Godot 3→4 迁移残留」两句撤回，换成 Windows COFF 证据（`0x180041c3f → 0x180041c6f → 0x180041cc0` = `get_tree`→`get_root`→`connect`，**`size_changed` 的发射者是根 Window 而不是输入框**）；该文件 §36 的「我方差异」条同步登记「我方 `SIGNAL_WIRING` 仍三条都连自身 ⇒ 与证据不符、已登记差异」——**实现一行未改**（按 `AGENTS.md` §0.5）。

**门槛读数**（本分支实跑）：`cargo test --offline` **1875 passed / 0 failed / 1 ignored**；三轴内容命中 **fire 647 / batch 647 / batch_conv 637**（`replay_attrib --drive fire|batch --policy default`、`batch_conv --policy strict`）；`check_doc_refs.py` **rc=0**；`docsec.py check` 对本文件与 `docs/16-client.md` 均通过（本节即本轮新节）；`guardrails.json` / `boundary_audit.tsv` / `f3_triage.tsv` / `na_ledger_full.tsv` / `denom_outside.tsv` / `docs/coverage-matrix.tsv` **一字未动**；`coverage_matrix.py --check` = **OK**、`function_coverage.py --check` = **全过**（C1/C2/C3 + M1–M8；F1=350 F2=70 F3=107，与本分支零 `src/` 改动一致）。

**遗留。** ① 2 份真值未复跑（`windows_effect_mixed_uniform_truth.json`、`windows_effect_step_truth.json`）——缺的条件只有一个：一个 **win32 x64 的 Python**，探针自带 DLL sha 校验与页保护还原，跑一条命令即可补齐这 2 份 + 7 850 行 tan/log10；② 3 834 行 x87 不可比，若要全对得上需绕开 unicorn 的 x87（按 Intel SDM 自实现 80-bit 软浮点或上真机）；③ 本轮**只落证据、没把 Windows 指令迁回 `src/`**（那是 `agent/pr1-src` 那一刀），落地时请引用本节夹具与 `fixtures/pr1_evidence_replay.tsv` 的命令。
   > **2026-11-30 补正（§186 落地后）**：本句原先还写着「**不要**引用 PR 里未入库的 `_scaffold/windows_math.rs`」—— 那是**当时**（master 尚无该文件）的实况。**现在它已入库**：`agent/pr1-src` 已并入 master（`03a85e5`），文件在 `src/_scaffold/windows_math.rs`（+522，**保留完整 ZPL-2.1 正文 + 修改声明 + 版权行**，见 §186.1 第 9 行与 `docs/02` 的模块归属说明）。⇒ 现在**可以**引用它，只是引用时要说明：它是 mingw-w64 的 **CRT 移植**（不是原版模块），原版是把 x87 内核静态链进 DLL 的；两者的数值返回位对齐依据仍是本节夹具。

## 186. T150 —— PR #1 的 `src/` **部分合并**：按「对源码级还原有用」逐文件挑，收了 10 份、挡回 6 份；三轴与回归实测把"game.rs 执行时序重写"挡在门外（2026-11-30，任务 `task-131` / 分支 `agent/pr1-src`）

**背景**：GitHub PR #1（`origin/pr/1`，2 commits，267 文件，+84523/−3116，基于 master `7162747`）**不整包合**，审核意见见 `docs/PR-1-REVIEW.md`。本轮回**只重放 `src/` 里对"源码级复原"有用的部分**，不是接受整包。预注册台账 `fixtures/pr1_src_absorb_plan.txt`（**先于动手提交**，`bd2d358`）。

---

### 185.1 逐文件：收了什么 / 依据是什么 / 没收什么 / 为什么

判据三条：**A 收** = 有地址/真值/指令依据的**原版模块复原**，落点必须是同名原版模块文件（`AGENTS.md` §0.4）；
**B 剪** = 内容有价值但落点/命名违规或依赖产品化代码 ⇒ 裁掉再收；**C 不收** = 产品化桥接 / 改生产默认 / 许可反转 / 带 Linux 红的测试 / 禁区目录。

| # | 文件 | PR 体量 | 收/不收 | 依据档 | 说明 |
|---|---|---|---|---|---|
| 1 | `src/graphwar_replay_player.rs` | +532/−66 | **A 全收** | 观测（Windows `nm` 真名 + objdump 指令） | **11 个方法名逐一命中原版真名**：`from_events`/`process`/`inject_events`/`go_to_next_tick`/`get_next_clip_checkpoint`/`pause`/`is_paused`/`toggle_pause`/`go_to_next_checkpoint`/`go_to_previous_checkpoint`（+ `freeze_tick_clock_if_running`）。把原先住在 `graphwar_game_client.rs` 里的 4 个方法迁回同名模块 ⇒ 台账 `0x3d6080/0x3d7270/0x3d7380/0x3d7630` 四行从 `graphwar_game_client.rs` 改指 `graphwar_replay_player.rs`，`process` 由 **F2 → F1** |
| 2 | `src/graphwar_tick_handler.rs` | +142/−… | **A 全收** | 观测（Windows VA 0x1801340b0/0x180134340 等） | 8 个方法；tick 边界依 `should_tick` 反汇编：`cmp edx,0x3b9aca00; sete al` ⇒ **严格大于**才到期（`Some(Duration::ZERO)` 不算）。这正是 master 登记为「我方已知差异」的 `t1==1 → ==0`（§44.6 / §51.5），按原版改回 |
| 3 | `src/graphwar_function_input.rs` | +89/−22 | **A 全收** | 观测（COFF 独立符号 RVA 0x35b00 + f32 `0.55` = RVA 0x14c846c 位型 `0x3f0ccccd`） | 新增 `update_sizes`；改正 `ready` 三条信号的**发射者**（root Window 的 `size_changed` + 自身两条文本信号），旧「原版信号必然失败」的结论作废 |
| 4 | `src/function_history_recorder.rs` | +70/−72 | **A 全收（含改名）** | 观测（writer `0x180102230`：`0x1801023c1` 写 entry+0x18 = player_id、`0x1801023c6` 写 +0x1c = soldier_id） | 旧字段名 `color`（RGB）/`player` **被原指令证伪** ⇒ 改 `player_id`/`soldier_id`；`handle_function_info_event` 补两道闸（先判 `Some` 再查 owner）。**测试改写见 §185.4** |
| 5 | `src/graphwar_life_manager.rs` | +109/−82 | **A 全收** | 观测（COFF 符号 + 本机 objdump，见 §185.2） | 三表分离：`alive` / `actual_death_tick` / `pending_deaths: tick→Vec<id>`；`set_queued_death` **只登记+广播**、`handle_tick` 用**等值 tick** 取桶后才 `set_alive` |
| 6 | `src/graphwar_shot_calculator/settle.rs` | +104/−… | **A 全收** | 观测（`radius > distance`：RVA 0x11ea27/0x11ea2c；截断/实体两遍：0x11e646/0x11e6b0/0x11ec1f；交错内核 0x11e1ea..0x11e3ba） | ①致死比较 `d <= radius` → **`d < radius`**；②**先按障碍截断、再在保留前缀上判致死**；③新增 `resolve_points_interleaved`（**只作可选策略**，见 §185.3）；`ShotOutcome` 增 `retained_len`/`stop_index` |
| 7 | `src/graphwar_target_manager.rs` | +16/−13 | **A 全收** | 观测（Windows 五关 setup 写点 RVA 0x71f48/0x73f3f/0x6afee/0x6ce62/0x79988 = level_6/8/10/13/17） | **纯注释**，代码零改动：`+0x11d` 的「一発で全部」开关由写点定死；`+0xc8/+0xcc` = `set_turn_limit` 的启用标志与上限 |
| 8 | `src/effect_drawer.rs`（+ 两个子文件） | +274/−21 (+276/+81) | **B 内容收、边界并回单文件** | 观测（RVA 0xc7400 的 56 B 组构造、0xbfe0b、0x14d4620 的 f64 `1/600`） | **审核 §3.3 的硬要求**：原版该模块是**单文件**（Android `.so` 的 `src/*.rs` 串只有 `src/effect_drawer.rs`、带 `:507`；DLL 符号无 `particles`/`runtime`/`EffectGroup`）⇒ 两块内容以**内联模块**并回 `src/effect_drawer.rs` 末尾、删掉 `src/effect_drawer/` 目录；引用路径逐字不变（调用方零改动）。`docs/02` §17.4 已登记 |
| 9 | `src/_scaffold/windows_math.rs` | +522（新文件） | **A 全收** | 观测 + 逐位（PR 侧 `windows_math_truth.tsv` 30 106 行，审核员重跑 MATCH） | mingw-w64 v12.0.0 `math/x86/*.def.h` 的 Rust/x87 内联汇编移植；**完整保留文件头 ZPL-2.1 正文 + 修改声明 + 版权行**。它不是原版模块（原版把 x87 内核静态链进 DLL）⇒ 按 §0.4 放 `_scaffold` |
| 10 | `Cargo.toml` / `Cargo.lock` | +16/−… | **A 收四个，剪掉 `socket2`** | 观测（原版 DLL 自己的路径串） | 收 `rand =0.8.5`（optional）/ `openh264 =0.6.1` / `openh264-sys2 =0.6.0`（**推断档**：原版 sys2 版本未知）/ `minimp4` git rev `f528d5dba523f926b575c1f1f60274233890d0c7`（与原版路径串 `minimp4.rs-…/f528d5d` **逐字相同**）。**`socket2` 不收**：原版是 0.5.7、PR 写 0.6 且 lock 0.6.5，「原版是否直接依赖它」未证 |
| 11 | `src/_scaffold/root_wiring.rs` | +535/−… | **B 只收最小接线** | 我方适配 | 只补 `KernelBus.particle_drawers` 弱表 + `register_particle_drawer`（`EffectDrawer::ready` 需要它，否则 `--features gdext-bindings` 编不过）。**不收** `project_life_tick`/`notify_effect_info`/host_server 相关那一大坨 |
| 12 | `src/_scaffold/diffconv.rs` / `replaydiff.rs` | +252 / +48 | **B 只收编译适配** | 我方适配 | 只把 `pending_destroy` 容器换成内核新形状（`HashMap<u32, Vec<[f64;3]>>`）、`tick()` 调新的 3 参 `drain_due_destroy`。**不收 PR 的预测器重写**（见 §185.3 的实测：它会把 `batch_conv` 从 637 打到 594） |
| 13 | `src/_scaffold/host_server.rs`(1114) / `host_server_class.rs`(92) / `scoped_tcp.rs`(589) / `scoped_tcp_class.rs`(116) / `media_export_class.rs`(186) / `game_recording_class.rs`(201) / `lan_v6_class.rs`(+191) | — | **C 全不收** | — | **产品化/桥接**，原版无对应物 ⇒ 按口径 **0 行进 527 分母**（审核 §3.1）。`merge_check.py` 的"产品化文件"闸也不会放它们进 master |
| 14 | `src/game.rs` | +423/−… | **C 本轮不收**（含 helper 也没收） | — | 审核 §3.5 ⑤⑥ 掐死两处（`DEFAULT_SETTLE_ORDER` / 胜负常量），**且实测：把它当作包整体收进来（含 helper、含 death-on-tick 时序重写）会让 `fire`/`batch` 从 647 掉到 604**（见 §185.3）。lead 的裁决 (b) 开放了改测试的口子，但**站不住的是三轴**，所以整包退回，理由与数据写进 §185.3 |
| 15 | `src/graphwar_function_evolutionator.rs`(+83) / `math_function.rs`(+32) / `graphwar_plane.rs`(+56) / `graphwar_remote_event_handler.rs`(+99) / `game_client`/`game_recorder`/`game_server`/`game_state_manager`/`lan_vbox` 等 | — | **C 不收** | — | 不在接收清单；且 `evolutionator` 的 Normal 复杂度改 `source_len + 2` 正是 PR 要换 `tests/server_match.rs` AI 种子（`[53;32]→[58;32]`）的根因 ⇒ 不收它，那条测试**种子一行没动**（lead 已单独另开任务判它） |
| 16 | `tests/**`（含新增 `host_server.rs`/`video_export.rs`/`windows_*` 等 22 份，+2894/−77） | — | **C 不收** | — | 任务书禁区；且 `tests/host_server.rs` 在 Linux 因缺 `SO_REUSEADDR` 会红（审核 §四.C） |
| 17 | `fixtures/**`（`windows_*` 真值表/probe）、`tools/**`、`client/**`、`recovered-src/**`、`licenses/*`、`LICENSE`、`docs/**` 除 02/06 | — | **C 不收** | — | 任务书禁区或别的 agent 负责。`license` 保持 **`UNLICENSED`**（审核 §3.4：一旦还原成功那些文件就是原作者的代码，我方无权授 MIT） |

---

### 185.2 关键证据：本机 objdump 复核（`.reference/windows/graphwarrust-2.0.60.dll`，sha256 `ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8`）

**地址口径踩过一次**：PE 的 COFF 符号表 **symbol value 是 section-relative**，`.text` VMA = `0x180001000`
⇒ **VA = 0x180001000 + value**、**RVA = 0x1000 + value**。第一遍按 `0x180000000 + value` 取，
整整低了 `0x1000`，反汇编出来是隔壁函数（已改正；PR 报的 RVA `0x104530/0x104050/0x103e50` 是对的）。

复跑：`objdump -t <dll> | grep -E 'destroy_obstacle|queue_destroy|life_manager19GraphwarLifeManager'`，
再 `objdump -d --start-address=0x180104050 --stop-address=0x180104530 <dll>`。

| 函数（COFF 真名） | RVA / VA | 指令层读到的 | 结论 |
|---|---|---|---|
| `GraphwarObstacleManager::queue_destroy_obstacle` | 0x104530 / 0x180104530 | `mov %r9d,0x28(%rsp)`（tick 当 map key）→ `call hash_one`(0x18010456b) → 直接探 `RawTable`（无 alloc）→ 唯一发方向 `call GraphwarEventQueue::add_event`(0x18010470f) | **队列阶段只登记 + 广播** |
| 同上 | 同上 | **全函数 `draw_circle` 出现 0 次** | **队列不改地形** |
| `GraphwarObstacleManager::handle_tick_event` | 0x104050 / 0x180104050 | `mov 0x8(%rdx),%eax`（事件载荷 tick）→ `hash_one`(0x18010408c) → `RawTable::remove_entry`(0x18010409f) → `call destroy_obstacle`(0x1801040f0) | 只在**事件 tick 恰好相等**那一颗上消费，**等值删**不是 `<=` 扫 |
| `GraphwarObstacleManager::destroy_obstacle` | 0x103e50 / 0x180103e50 | `call GraphwarObstacleData::draw_circle`(0x180103ed4) | **地形真的在这里被刷掉** ⇒ "提交"是第二步 |
| `GraphwarLifeManager::set_queued_death` | 0x11b2e0 / 0x18011b2e0 | `hash_one`(0x18011b306) 写 map 条目 → `call add_event`(0x18011b48b)；**全函数 `set_alive` 出现 0 次** | **预告阶段不改 alive** |
| `GraphwarLifeManager::handle_tick_event` | 0x11b530 / 0x18011b530 | `mov 0x8(%rdx),%ebp`（事件 tick）→ `hash_one`(0x18011b56b) → `RawTable::remove_entry`(0x18011b57e) → 循环内 `call set_alive`(0x18011b5bd) | **alive 只在"tick == death_tick"的整数 TickEvent 上被改**；漏掉的 bucket 不补交 |

⇒ **"预告（登记+广播）"与"提交（改 alive / 改地形）"在指令层是两步**，这是 lead 裁决 (b) 的 ② 号条件，
**成立**。但这只说明该模型**方向对**；能不能进 master 还要看三轴（§185.3）。

顺带两条副产物：
* 同一 `handle_tick_event` 尾部还 `call rand::thread_rng`(0x1801042c1) + `rand_distr::normal::Normal::sample`
  ⇒ **`rand` 的原版用法不只在粒子**（随机障碍生成也走它），`Cargo.toml` 里那条注释据此写。
* `GraphwarGraphicsManager::handle_entity_removed_event` 与 `GraphwarObstacleManager::handle_tick_event`
  **代码完全同一份地址**（ICF 折叠）⇒ 用地址反查名字时这两个名字会撞，别当成两条函数。

---

### 185.3 ⚠️ 本轮最重要的负结论：**`game.rs` 的执行时序重写不能单独收**（实测数据，不是推断）

lead 2026-11-30 的裁决 (b) 开放了"改 4 个测试文件"的口子以换取 `game.rs`（`pending_destroy` 重定型 /
死亡由整数 TickEvent 提交 / `execute_results` 的 tick 字段改期）。② 号条件（§185.2）成立，
所以我把整包收进来实测了三条轴 —— **结果是硬回归**：

| 配置（同一台机、同一份冻结快照 403 条目 / 401 份回放、`--policy strict` / `--drive default`） | `fire` 内容命中 | `batch` 内容命中 | `batch_conv` 内容命中 |
|---|---|---|---|
| **master 基线**（`a00f8d3`） | **647** | **647** | **637** |
| **(a) 本轮交付**（`settle`+`life`+`tick`+`replay_player`+`effect_drawer`+…，**不收 game.rs**） | **647** | **647** | **637** |
| (b) = (a) + **PR 的 `game.rs` 执行时序重写**（`DEFAULT_SETTLE_ORDER` 仍按裁决保持 `S3ArrivalHoles`；`diffconv` 只做编译适配） | **604**（−43） | **604**（−43） | 637 |
| (c) = (b) + 把默认档**临时**改成 `SampleInterleaved`（只为测耦合，**未提交**） | 604 | 604 | 637 |
| (d) = (b) + **PR 的 `diffconv` 预测器重写**（它把预测器也改成新时序模型） | 604 | 604 | **594**（−43） |
| (e) = (d) + `GW2_SETTLE_ORDER=sample` | 604 | 604 | 604 |

**读法（三条都重要）**：
1. **换不换默认档都救不回来**（c 与 b 一样、e 只回到 604） ⇒ 这 **不是**「§3.5 ⑤ 那条默认档」一处的错，
   而是**整包时序模型与 PR 里另外几份文件耦合**（`math_function.rs` +32、`graphwar_plane.rs` +56、
   `graphwar_game_state_manager.rs` +13 等，都不在接收清单）—— 单收 `game.rs` 只是把"预告/提交分离"
   搬进来，却把**爆炸点/挖洞点**（`hole_point` 被摘掉、改用原始采样点）与**三类报文 tick 字段**
   （`FunctionActive.active_tick = T+60`、`LifeQueuedDeath.tick`、`EffectInfo.start_tick`）一起换了，
   而这三个正是 `fire`/`batch` 内容命中逐字节比对的字段。
2. PR 自报的 `fire 647 / batch 647` **在本机复现不出来**（除非把它整包的另外几份文件一起收）；
   ⇒ 「PR 的 647」不是**这份 `game.rs`** 的读数，review 表里那两行 647 应理解为**整包**读数。
3. **`batch_conv` 637→647 的 +10 也复现不出来**：只收 `settle.rs` 判据修正是 637（§185.5 的 (a) 行），
   收 `game.rs` 时序重写是 637，收 `game.rs` + PR 的 `diffconv` 是 **594**（更差）。
   ⇒ **本轮没有任何配置能让 `batch_conv` 涨到 647**。审核 §四.A 记的那条 "+10 是真实进步"，
   在本分支的实测里**不成立**（除非连 PR 的其它 src 文件一起收）。这条必须让 lead 知道：
   它影响 `guardrails.json` 要不要重登记（**本轮一个字节没动**，见 §185.5）。

⇒ **处置**：`game.rs`（含你点名可收的 helper）**整包退回**，登记给 lead 另开任务**先跑三轴**再谈。
本轮不带它的代价很小：`execution_deadline()`/`collision_targets()` 这些 getter 现在没有消费者，
硬塞进来只会是"为编译而收产品代码"（任务书明令禁止）。

---

### 185.4 `tests/` 改动：**2 个文件、逐条可核**（没有一条是删断言）

| 文件:行 | 旧期望 | 新期望 | 依据（原版证据） |
|---|---|---|---|
| `tests/last_five.rs:234` | `fhr::COLOR_OFFSET == 24` | `fhr::PLAYER_ID_OFFSET == 24` | 名字改正、**数值不变**：writer `0x1801023c1` 写 entry+0x18 = player_id |
| `tests/last_five.rs:235` | `fhr::PLAYER_OFFSET == 28` | `fhr::SOLDIER_ID_OFFSET == 28` | `0x1801023c6` 写 entry+0x1c = soldier_id |
| `tests/last_five.rs:236-238` | 三条 `…OFFSET ± 4` 关系式 | 同三条，改新名字 | 同上；**关系式一条没少** |
| `tests/last_five.rs:263-265` | `on_function_fire(text, 0x00ff_0000, 1)` / `(0x0000_ff00, 2)` | `on_function_fire(text, 229, 230)` / `(231, 232)` | 两格是 ID 不是 RGB（同上）。**方法名/调用次数/条数(3)/去重(2)/文本(`x^2`) 断言一字未动** |
| `tests/last_five.rs:269` | `.color == 0x0000_ff00` | `.player_id == 231` | 同上 |
| `tests/last_five.rs:270` | `.player == 2` | `.soldier_id == 232` | 同上 |
| `src/_scaffold/api.rs:2335`（**src 内联测试**，不是 `tests/`） | `d == radius` 判死（`hits == 1`） | `hits == 0` | 原版致死比较是 `radius > distance`（RVA 0x11ea27/0x11ea2c，**严格大于**）⇒ 旧「含等号」是被证伪的推断。**断言保留**（只改期望）+ **新增**两侧 `±1e-12` 两个点把"严格"从两侧钉住 |

**`tests/` 里没有第二个文件被改**：`graphwar_game_state_manager.rs` / `sim_turns.rs` / `live_hits.rs` /
`server_match.rs` 全部**保持 master 原样**——因为 `game.rs` 整包没收（§185.3），那 4 份测试就不需要动。
（lead 裁决 (b) 给的口子**没有用掉**；`server_match.rs` 的 `[53;32]` 种子一行没动。）

---

### 185.5 门槛读数（本机实跑；复跑命令见各节）

| 项 | master 基线 | **本轮交付** |
|---|---|---|
| `cargo test --offline` | 1875 / 0 / 1 ignored | **1901 / 0 / 1** |
| `cargo test --offline --features gdext-bindings` | 编过（本树首测 3 failed） | **2069 / 0 / 1** （补齐 `register_particle_drawer` + 把 2 处按旧 life 语义写的探针/期望值改到新两表语义，`69fe016`+`820fa2f`） |
| 三轴 `fire` / `batch` / `batch_conv` | 647 / 647 / 637 | **647 / 647 / 637**（**一位没退**；`guardrails.json` **一字节未动**） |
| `function_coverage.py --check` | F1 350 / F2 70 / F3 107；A 66.4% | **F1 351 / F2 69 / F3 107**；C1/C2/C3 全 0 |
| 口径 A / B / B′ / D_A | 350/527=66.4% / 350/426=82.2% / — / 350/659=53.1% | **351/527=66.6% / 351/426=82.4% / 351/433=81.1% / 351/659=53.3%** |
| `M1_strict` / `M1_1to1` | 261 / 280 | **265 / 281**（+4 来自 replay_player 的 4 个方法改挂对 `GraphwarReplayPlayer` 类型） |
| `coverage_matrix.py --check` | OK | **OK**（生成物已重跑：`docs/coverage-matrix.tsv` / `docs/149`） |
| `boundary_audit.py --check` | match 441 / mismatch 0 | **match 441 / mismatch 0**（**527 分母未动**） |
| `denom_outside`（台账） | — | 已重跑；`--check-ledger` 通过 |
| `docsec.py check docs/06` | 182 节 / 断号 43、89 | 同（**无重复号/无空心节**） |
| `check_doc_refs.py` | rc=0 | **rc=0** |

脚注：gdext 模式下 `graphwar_function_evolutionator::tests::time_budget_stops_early_without_changing_semantics` **偶发红**（墙钟预算测试，本文件一行未改、重跑即绿）⇒ 属**既有 flaky**，不记为本轮回归；为确认这点，同一命令连跑两次，第二次全绿。

**`+26` 条测试全是 PR 文件随附的 inline 测试**（replay_player 11 个方法的行为测试、tick_handler 的严格边界、
life_manager 的三表语义、settle 的交错内核、function_input 的 `update_sizes`）。§0.2：**条数不是进度**。

**净收益（相对复原目标）**：`replay_player` 的函数归属正了 4 行 + `process` F2→F1；
`tick_handler` 的"已知差异"消掉一条；`life_manager` 的"两张表 + mode 分支"从**推断**升成**指令级**；
`effect_drawer` 的文件边界改回原版单文件；`windows_math` 补上 Win CRT 数值路径。

---

### 185.6 留给 lead 的账（本轮**明确没做**，不是漏了）

1. **`src/graphwar_video_writer.rs`（+186/−142，真 OpenH264 编码）** —— 内容与证据都够
   （Windows RVA 0x343f0/0x34640/0x33e20；真编码 + 真封装），但**要改 `tests/graphwar_video_writer.rs` 的既有断言**
   （`write_video` 由 `Option` 变 `Result`、`add_frame` 的尺寸前置检查、`2×2/4×4` 小帧会被 Cisco 2.4.1 以
   native error 5 拒绝），而它**不在 lead 允许改的 4 个文件之内** ⇒ 本轮不收。
   ⇒ **副作用要记账**：`Cargo.toml` 里 `openh264` / `minimp4` 现在是 **unused dependency**（`cargo` 会 warning），
   因为唯一消费者没进来。要收就一句话：把那 4 处断言按 PR 改 + 收 `graphwar_video_writer.rs` 与
   `_scaffold/media_export_class.rs` 的**纯编码部分**（不含 host_server 那一坨）。
2. **`src/game.rs` 执行时序重写** —— 见 §185.3 的六行实测矩阵。要收必须把 PR 的
   `math_function.rs` / `graphwar_plane.rs` / `graphwar_game_state_manager.rs` 一起判，**并在 401 份冻结语料上跑三轴**；
   单独收 = `fire`/`batch` 各 −43。
3. **`src/graphwar_function_evolutionator.rs`** —— Normal 复杂度改 `source_len + 2`；审核里没有该证据的支持，
   且会让 `tests/server_match.rs` 的 AI 种子（`[53;32]`）失效。已按 lead 指示单独登记。
4. **`EffectData` / `EffectGroup` 的类型名**（审核 §3.5.3）：真 56 B 组现在叫自造名 `EffectGroup`，
   而原版名 `EffectData` 还留在**已被证伪的 48 B 模型**上。改名会波及 `tests/effect_drawer.rs` 与
   `_scaffold/` 的现有用法 ⇒ 不在本轮 4 个可改测试文件内，登记。
5. **PR 的 `fixtures/windows_*` 真值表**（30 106 行 math truth、execution timing、campaign target reset 等）
   与 `tools/windows_*_probe.py` —— 本轮按禁区不收，**所以本分支注释里引到它们的句子都标了「本分支未收」**。
   这些夹具是 PR 最硬的取证资产，建议由 lead 单独按 `fixtures/` 域收。
6. **`docs/02` §21 的 effect_drawer 五行 `src_line`** —— 本轮**之前就已过期**（复核见 §17.4 的登记行），未重算。
7. **`docs/18-build.md` 的 git 依赖说明**（审核 §六-改后再收 4）—— 本轮只在 `Cargo.toml` 注释里写了
   `minimp4` 的 rev 依据与 `openh264` 版本链，没动 `docs/18`（不在本轮文档可改范围）。

## 187. 复核纪律：一个「数」能不能引用，先过这几条判据（通用，不是某一轮的记录）

- **复核立场**：任务是**找出问题**，不是确认它对。每条只给三态之一：**一致** / **不一致（哪处、实测是什么）** /
  **无法判定（缺什么）**；「无法判定」必须写出缺的那件东西（产物 / 工具链 / 样本 / 真值）。
- **文档审计四类**：① 过时数字（写"现在的状态"却用旧值 ⇒ 改真值；写"某一轮看到了什么" ⇒ 保留并标「当轮」）；
  ② 互相冲突（取**更硬的一方**：逐位 > 观测 > 代码/生成物 > 散文，并把弱的改掉或加注）；③ 可整合的重复；
  ④ 失效引用（标签号 vs 目标号、相对层级、路径已不存在）。
- **数字必须带三样**：**轴名** + **树（提交号）** + **口径**。「一棵树一个数」——两个数都是真跑出来的、但跑在不同树上时
  不可比；「表头比数字更容易错」——历史上 `1074` 三次测量都对，错的只有它上面那行的轴名。
- **反事实不许写成"已达成"**：`66/291 → 198/291` 那个箭头把「若改成 X，则 Y（未合入）」写成了结果。
- **预注册 vs post-hoc**：配置/阈值在看到留出半结果**之后**才改的，只能当"下一轮要预注册验证的新假设"。
  例：78.18 % 是 23 组并列桶在留出半上的**最大值**，工具自己的预注册规则选中 76.4 % ⇒ **引用 76.4**；
  n=165 上 1 个样本 = 0.61 点，1–2 点的差不可判定（要压窄必须扩样本 + 用**配对**检验）。
- **泄漏控制：精确去噪 > 钝器**。判"某特征是不是真值泄漏"要①按函数逐条扣掉它自己那几条真值数字（精确）、
  ②**逐样本归因**（每条翻转由什么构成）、③给上界（最多值几个样本）。**钝器不能当上界**：
  `2..255` 里 251/254 本身就是合法的 `Location` 行号/列号 ⇒ 它等价于"把整段删掉"。
  历史教训：`strs` 特征就是 `panic::Location` 的 `file` 字段（正对照 348/348 带、目标集合 11.8 % 带）⇒
  **任何从 `Location` 派生的特征都要先消融再报**。
- **分母伪影要条件化**：「正对照 21.0 % vs 目标 2.7 % = 7.8×」是伪影 —— 正对照 100 % 带 `Location`（这是真值的**定义**），
  目标只有 20.3 % 带；条件化后 21.0 % vs 13.4 % = **1.57×**。
- **判别力 ≠ 边际准确率**：一个特征可以"判别力 +0.696"而"叠上去边际 −2 个样本"。修好一个真问题（4 个特征从负信号变强信号、
  单独配置 +4.8 点且配对显著）**不等于**会涨 headline；报"没涨"要说清是"没判别力"还是"已被现有特征吃掉"。
- **闸门必须全局，并要造会开火的人为用例**：单射闸门只在**分片内**计数 ⇒ 跨片共靶（结构孪生常地址相邻、被切到不同片）
  永远看不见（实测 25 组 / 56 行漏网，至少 31 行必错）。改成全局重算之后要加**负对照**（人为造重复真值 ⇒ 闸门必须开火）。
  同理：编译期闸 `assert!(四者之和 == COUNT)` 只保证**和**、不保证**分布**（`15/2/5/0` 也编得过），
  钉分布的是逐槽断言 + 运行时常量双向对拍。
- **大小数比较的基址陷阱**：`0x7fff_ffff_ffff_ffff`（`isize::MAX`）不是 `0x8000_0000_0000_0000`（2^63）；
  同一组立即数按错基址复算会得出"文档与指令差 1"。判据 = **指令 + 基址 + 结果**三样一起看。
- **解析/边界三条坑**：① 父仓库 oracle 在**无主 `)`** 上截断表达式（语料里 8 发），照抄会把 2 批内容命中判成"不自洽"
  ⇒ 复核须跳过无主 `)`（`src/math_function.rs` 的 `skip_stray_close`）；② `.eh_frame_hdr` 的表项编码 **`0x3b` 是 datarel**
  （基址 = 表自身），当 pcrel 解会得到 13,430 个**错地址**（`funcstarts.pkl` 的毛病）；
  ③ capstone 里 `call qword ptr [rip+…]`（GOT 槽调用）**不属于 `lea` 形态**，只扫 `lea` 会漏
  —— 找"谁用了这个函数指针"必须单独扫 `call *槽`。

# AGENTS.md — gw2-rebuild 仓库开发与审查约定

## 0. 项目目标与六条核心标准

**最终目标：还原出 Graphwar II 的源代码。**
本工程不是“造一个能玩的替代品”或“第三方开源重写”；构建行为一致的二进制只是中间步骤，**文件、模块、函数边界与数据结构与原版对齐**才是终点。文档需要同时服务于分析游戏机制与撰写攻略，因此清晰准确的说明与代码同等重要。

1. **所有原版模块都在复原范围内**：原版 Linux `libgraphwarrust.so` 包含 **13,503** 个函数（Ghidra `.text` 侧 **13,263** 个）、**82 个模块**（以未 strip 的 Android 2.0.60 `.symtab` 为准：`66 scope=graphwar + 16 scope=other`）。界面细节（如准备圈、弹窗尺寸、图标底色）均属于原版 Rust 控制器源码的一部分，不是可忽略的外观细枝末节。
2. **进度按原版分母计算，不按测试条数计算**：`cargo test` 与客户端 `selftest` 仅作回归保护，不构成复原证据。复原进度看原版可归属函数与模块中已还原并验证的比例。
3. **结论必须标注四档证据等级**：`逐位`（与真二进制逐字节/逐位对拍）/ `观测`（反汇编地址、真实报文、真机渲染帧）/ `推断`（有间接依据但未证，必须写清缺口）/ `未知`。严禁将推断写成确定结论，诚实标明未知优于强行凑数。
4. **`client/` 中的屏幕控制器尚非原版源码**：原版界面控制器位于 Rust `.so` 中（`play_screen_control`、`entity_drawer`、`player_screen_control` 等）；原版 `.pck` 内的 105 个 `.gdc` 仅含小控件与 AdMob 插件。当前 `client/src/screens/*.gd` 是对照 `.tscn` 与截图重写的仿制控制器，其流程与时序缺少原版证据。正确演进方向是**将控制器迁回原版同名 Rust 模块，视图层使用回收的原版 `.tscn`/`.gd`**。
5. **外部物证裁判原则**：每项行为必须指向反汇编地址、真实报文或真机渲染帧，否则不得标注为“已复原”。测试断言由实现者自行编写时只能证明自洽，不能证明与原版等价。
6. **文档保持真实同步**：发现文档存在过时描述或与代码/台账不符时，应就地修正；无法当场裁决的冲突登记至 `docs/CONFLICTS.md`。

## 1. 四条基本规则

1. **证据分层**：
   - **主证据**：二进制指令与常量数据（`逐位`）。
   - **观测证据**：真实抓包、回放语料、真机渲染帧（覆盖所观测到的运行）。
   - **线索**：玩家经验与社区描述——不计入证据等级，但可记录来源以指引逆向方向。
2. **代码不自我证明**：行为正确性以原版二进制为准。修改 `src/` 后必须保证 `cargo test --offline` 全绿；若真值夹具需要变动，必须回到上游 `analysis/` 使用 unicorn 或原版机器码复核。
3. **不提交版权素材与二进制衍生品**：`rsc/`、`*.pck`、`client/assets/` 及反编译媒体产物一律 gitignore，绝不入库。
4. **文件名即归属证据**：`src/` 根目录下的文件必须对应 82 个原版模块之一（对照表见 `docs/02-module-map.md` 与 `docs/coverage-matrix.tsv`）。所有自建桥接、GDExtension 入口封装、C ABI、对拍器、Broker 服务端、ChaCha/gzip 兼容实现必须放在 `src/_scaffold/` 中。尚未明确边界的多模块混装文件不盲目拆分，先登记在 `docs/02-module-map.md` §5。

## 2. 目录结构

```text
src/            Rust 复原实现（文件名对应原版 82 模块；自建桥接与工具统一位于 src/_scaffold/）
tests/          对齐真二进制与回放夹具的验收测试（条目动态增长，不在文档中写死）
fixtures/       纯文本真值夹具与覆盖率台账（生成脚本见 tools/gen_fixtures.py 等）
examples/       命令行工具（serve_match / replay_attrib / batch_conv / ai_explain 等）
tools/          静态分析、对拍、解包与校验脚本
client/         Godot 4.7 客户端（控制器层仍为 GDScript 仿制品，见 §0.4）
docs/           按主题组织的技术文档（总索引见 docs/INDEX.md，冲突表见 docs/CONFLICTS.md）
docs/guide/     面向攻略作者的机制手册（每条结论附四档证据标记）
recovered-src/  由 tools/pck_extract.py 从正版 .pck 回收的原始文本文件（164 个）
rsc/            本地解包产物（gitignore）
.agent-work/    临时工作区（gitignore，可随时清理，不得写入长期文档证据链）
```

## 3. 常用命令

本机外部参考依赖统一位于 `$PWD/.reference/`（已 gitignore，含 `cargo-home`、`venv`、`godot`、`game`、`replays/gw2-replays-snapshot`、`steam`、`windows`、`upstream`）：

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target

cargo test --offline
cargo test --offline --features gdext-bindings

$PWD/.reference/venv/bin/python tools/callers.py --module graphwar_turn_manager.rs
$PWD/.reference/venv/bin/python tools/ptr_slots.py 0x3c2bc0
$PWD/.reference/venv/bin/python tools/const_xrefs.py 50.0 30.0
python3 tools/pck_extract.py --verify
HOME=$PWD/.agent-work/fakehome bash client/run.sh selftest
```

## 4. 关键技术约定与常见陷阱

- **地址空间**：仓库文档、`analysis/funcstarts_ghidra_va.pkl` 与 `tools/` 输出中的地址统一为 **ELF vaddr（= RVA）**，frida 下断为 `base + RVA`。仅 Ghidra/REA 反编译文本中的 `FUN_` / `_DAT_` 需要加 `0x100000`。
- **函数指针派发**：Rust 大量通过 GOT 槽（`call *0x…(%rip)`，`R_X86_64_RELATIVE`）间接调用，仅查 `call rel32` 为零不代表未调用。凡给出负结论，须先用已知阳性槽（如 `0x9bac98`）验证扫描器有效。
- **`panic::Location` 归属**：位于 `.data.rel.ro`，必须解析 `.rela.dyn` 重定位还原文件名与行号（自校验：解析器 `0x4ed670` 应落 `src/math_function.rs`；纯计算函数如求值器 `0x4eb9d0` 无 panic 点则无锚）。
- **三处静默不生效陷阱**：
  1. 增删 `.gd` / `.gdextension` 后未运行 `godot --headless --path client --import`；
  2. `cargo build` 后未将新的 `libgw2_rebuild.so` 复制覆盖 `client/libgw2_rebuild.so`；
  3. 仓库根残留旧的 `target/debug/examples/serve_match`。
- **回放帧采集硬闸**：`tools/frame_capture.py --flow replay` 必须携带 `--seed-replays`，否则两侧均停在空列表黑屏，产生虚假的 `0 px` 差异。
- **冻结语料只读**：三轴基线基于 `.reference/replays/gw2-replays-snapshot/replays`（401 份回放 + `MANIFEST.tsv` + `SHA256SUMS`，共 403 条目，sha256 登记在 `fixtures/guardrails.json`）。严禁混入新回放，新样本须另放目录。
- **worktree 与 `/tmp` 隔离**：每棵 worktree 必须使用独立的 `CARGO_TARGET_DIR`，共用会导致增量编译静默跳过或测试计数漂移。`/tmp` 为逐命令 tmpfs，跨命令临时文件请放入 `.agent-work/`（且勿在正式文档中引用 `.agent-work/` 路径）。

## 5. 合并纪律（强制）

### A. 合并前检查（在分支侧执行）

1. **运行机器检查**：
   ```bash
   python3 tools/merge_check.py --branch agent/<topic> --base master --no-report
   ```
   检查大文件三档限制（代码/文档 ≤ 100 KB；`fixtures/` 文本真值表默认 ≤ 8 MB；二进制任何大小均拦截）、禁区文件与临时目录污染。
2. **重跑三份派生台账**：若修改了 `src/`，必须在分支内重跑并提交以下三份生成物：
   - `python3 tools/coverage_matrix.py`（更新 `docs/coverage-matrix.tsv`、`docs/149-coverage-matrix.md`）
   - `python3 tools/function_coverage.py`（更新 `fixtures/function_coverage.tsv`）
   - `.reference/venv/bin/python tools/global_triage.py --denom-outside`（更新 `fixtures/denom_outside.tsv`）
3. **核对变更与复算数据**：检查 `git diff --name-only`，审阅核心代码改动与遗留项清单，亲自复跑报告中的关键数字，不得未经复算直接采信。
4. **文档结构校验**：若修改了 `docs/06-verification.md` 或 `docs/16-client.md`，必须通过：
   ```bash
   python3 tools/docsec.py check docs/06-verification.md
   python3 tools/docsec.py check docs/16-client.md
   python3 tools/check_doc_refs.py
   ```
5. **保护 `docs/HANDOVER.md`**：合并后确认 `docs/HANDOVER.md` 未被其他分支的局部交接文档意外覆盖。

### B. 合并后验证（在 master 侧执行）

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target

cargo test --offline
cargo test --offline --features gdext-bindings
python3 tools/coverage_matrix.py --check
python3 tools/check_doc_refs.py
# 三轴回放护栏必须分别运行、分别汇报轴名与命令
R=.reference/replays/gw2-replays-snapshot/replays
cargo run --release --offline -q --example replay_attrib -- --dir $R --drive fire  --policy default --json .agent-work/f.jsonl
cargo run --release --offline -q --example replay_attrib -- --dir $R --drive batch --policy default --json .agent-work/b.jsonl
cargo run --release --offline -q --example batch_conv    -- --dir $R --policy strict --drive batch
```

涉及客户端改动时，同步运行 `client/tools/*.gd` 全部检查脚本。

### C. 禁止事项

- 禁止仅凭 `cargo test` 通过即合并分支；
- 禁止手工解冲突后不跑 `docsec.py` 直接提交；
- 禁止只报数字不带驱动轴名、口径与可复跑命令；
- 禁止未在本机复算即把他人或他机的数字直接写入文档。

## 6. Git 提交与推送规范

- **分支**：主线分支为 `master`；子 agent 推送至 `agent/<topic>` 分支，不直接推送 `master`。
- **推送命令**（绕过本机 ssh 配置权限问题）：
  ```bash
  GIT_SSH_COMMAND="ssh -F /dev/null" git push origin master
  ```
- **提交作者**：统一使用全局 git 配置（`Cmd-GZ <newsupergodg@gmail.com>`），禁止使用 `git -c user.name=...` 或环境变量覆盖提交者信息。
- **双仓隔离**：上游 `Cmd-GZ/graphwar2-analysis` 与本仓库 `Cmd-GZ/graphwar2-rebuild` 互不包含，本仓库内容不得提交至上游。

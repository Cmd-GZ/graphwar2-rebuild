# AGENTS.md — gw2-rebuild 仓库开发与审查约定

## 0. 项目目标与六条核心标准

**最终目标：还原出 Graphwar II 的源代码。**
本工程不是“造一个能玩的替代品”或“第三方开源重写”；构建行为一致的二进制只是中间步骤，**文件、模块、函数边界与数据结构与原版对齐**才是终点。文档需要同时服务于分析游戏机制与撰写攻略，因此清晰准确的说明与代码同等重要。

1. **所有原版模块都在复原范围内**：原版 Linux `libgraphwarrust.so` 包含 **13,503** 个函数（Ghidra `.text` 侧 **13,263** 个）、**82 个模块**（以未 strip 的 Android 2.0.60 `.symtab` 为准：`66 scope=graphwar + 16 scope=other`）。界面细节（如准备圈、弹窗尺寸、图标底色）均属于原版 Rust 控制器源码的一部分，不是可忽略的外观细枝末节。
2. **进度按原版分母计算，不按测试条数计算**：`cargo test` 与客户端 `selftest` 仅作回归保护，不构成复原证据。按原版分母分别报告模块归属、起点指认、源码边界与行为证据。指认率的适用范围见 `re/docs/00-status.md` §2.1。
3. **结论必须标注四档证据等级**：`逐位`（与真二进制逐字节/逐位对拍）/ `观测`（反汇编地址、真实报文、真机渲染帧）/ `推断`（有间接依据但未证，必须写清缺口）/ `未知`。严禁将推断写成确定结论，诚实标明未知优于强行凑数。
4. **`client/` 控制器层已完成原版化切换，但源码级复原仍以 Rust 函数分母为准**：原版界面控制器全部位于 Rust `.so` 中（`graphwar_root_node`、`play_screen_control`、`entity_drawer`、`player_screen_control` 等）；原版 `.pck` 内的 105 个 `.gdc` 仅含小控件与 AdMob 插件。经过 Wave 2–4 切换，**`client/scenes/main.tscn` 已与 `re/recovered-src/main.tscn` 逐字节一致、`client/src/` 中的 GDScript 仅保留回收的原版视图脚本 `views/*.gd`（0 份仿制 GDScript 控制器或外壳脚本），全部 15 屏与四模式 60 Hz 运行时均由原版同名 Rust 控制器驱动**（C-15 已关闭）。切勿将客户端可运行或整端切完等同于全部 13,503 个原版函数复原完成——函数级缺口仍以 `re/fixtures/function_coverage.tsv` 与 `re/docs/161-manager-gaps.md` 为准。
5. **外部物证裁判原则**：每项行为必须指向反汇编地址、真实报文或真机渲染帧，否则不得标注为“已复原”。测试断言由实现者自行编写时只能证明自洽，不能证明与原版等价。
6. **文档保持真实同步**：发现文档存在过时描述或与代码/台账不符时，应就地修正；无法当场裁决的冲突登记至 `re/docs/CONFLICTS.md`。

## 1. 五条基本规则（含源码区与逆向工作区隔离规范）

1. **证据分层**：
   - **主证据**：原版指令与常量数据。明确核对常量位型、执行结果或报文字节一致时，对所比字段标 `逐位`。
   - **观测证据**：反汇编中的控制流、真实抓包、回放语料、真机渲染帧（`观测`，结论限于所见路径和样本）。
   - **线索**：玩家经验与社区描述——不计入证据等级，但可记录来源以指引逆向方向。
2. **代码不自我证明**：行为正确性以原版二进制为准。修改 `src/` 后必须保证 `cargo test --offline` 全绿；若真值夹具需要变动，必须回到上游 `analysis/` 使用 unicorn 或原版机器码复核。
3. **不提交版权素材与二进制衍生品**：`rsc/`、`*.pck`、`client/assets/` 及反编译媒体产物一律 gitignore，绝不入库。
4. **双区物理隔离（复原源码区 vs. `re/` 逆向工作区）**：
   - **复原源码区（仓库根 `src/`、`client/`、`README.md`、`client/README.md`）**：`src/` 下**严格只放 `lib.rs` 与 82 个原版扁平 `.rs` 模块文件**（对照表见 `re/docs/02-module-map.md` 与 `re/docs/coverage-matrix.tsv`），零子目录、零自造模块文件。
   - **逆向工作区（`re/`）**：所有自建桥接、C ABI、对拍器、诊断探针、离线模拟、Broker 服务端放在 `re/scaffold/`；所有真值夹具、地址映射表（`re/fixtures/addr_pins.tsv` 等）放在 `re/fixtures/`；反汇编与对拍工具放在 `re/tools/`；验收测试与 CLI 工具分别位于 `re/tests/`、`re/examples/`；回收参考文本位于 `re/recovered-src/`；逆向技术文档与机制手册位于 `re/docs/`。
5. **源码英文简洁注释规范**：`src/` 下的 Rust 源码注释以及顶层 `README.md`、`client/README.md`、`re/README.md` 统一使用**简洁、地道的英文**。严禁在 `src/*.rs` 中堆砌逆向过程长文、反汇编地址表或 `0x...` 裸地址引用——地址归属统一登记到 `re/fixtures/addr_pins.tsv` 等外部台账中，机制分析与逆向论证统一写入 `re/docs/`。

## 2. 目录结构

```text
src/               纯净 Rust 复原实现（仅含 lib.rs + 82 个原版扁平模块，英文精简注释）
client/            Godot 4.7 客户端（入口 `scenes/main.tscn`、`name_label.tscn`、20 份场景与 44 份 `src/views/*.gd` 原版视图；零仿制控制器）
re/                逆向工程与验证工作区（与复原源码严格物理隔离，说明见 re/README.md）
  scaffold/        自建桥接、诊断探针、C ABI、回放对拍器与离线驱动层
  fixtures/        纯文本真值夹具、覆盖率台账与外部地址指认表（addr_pins.tsv 等）
  tools/           静态分析、Unicorn 原生机器码对拍、资源提取与台账校验脚本
  tests/           对齐真二进制与回放夹具的验收测试套件（Cargo workspace 成员 gw2-re）
  examples/        命令行分析工具（serve_match / replay_attrib / batch_conv / ai_explain 等）
  recovered-src/   由 re/tools/pck_extract.py 从正版 .pck 回收的原始文本参考件（161 个，另含 MANIFEST.tsv / README.md / .gitignore 共 164 文件）
  annotations/     从 master 完整迁移的按模块逆向注释归档（地址/指令/位型/推导/证据等级，由 re/tools/extract_annotations.py --check 校验）
  docs/            逆向技术文档（总索引见 re/docs/INDEX.md，冲突表见 re/docs/CONFLICTS.md）
  docs/guide/      面向攻略作者的机制手册（每条结论附四档证据标记）
rsc/               本地解包产物（gitignore）
.agent-work/       临时工作区（gitignore，可随时清理，不得写入长期文档证据链）
```

## 3. 常用命令

本机外部参考依赖统一位于 `$PWD/.reference/`（已 gitignore，含 `cargo-home`、`venv`、`godot`、`game`、`replays/gw2-replays-snapshot`、`steam`、`windows`、`macos`、`upstream`）：

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target

cargo test --offline
cargo test --offline --features gdext-bindings

$PWD/.reference/venv/bin/python re/tools/callers.py --module graphwar_turn_manager.rs
$PWD/.reference/venv/bin/python re/tools/ptr_slots.py 0x3c2bc0
$PWD/.reference/venv/bin/python re/tools/const_xrefs.py 50.0 30.0
python3 re/tools/pck_extract.py --verify
HOME=$PWD/.agent-work/fakehome bash client/run.sh selftest
```

## 4. 关键技术约定与常见陷阱

- **地址空间**：仓库文档、`analysis/funcstarts_ghidra_va.pkl` 与 `re/tools/` 输出中的地址统一为 **ELF vaddr（= RVA）**，frida 下断为 `base + RVA`。Ghidra/REA 反编译文本中的 `FUN_` / `_DAT_` 地址等于 `vaddr + 0x100000`，换回本仓库地址时减去 `0x100000`。
- **函数指针派发**：Rust 大量通过 GOT 槽（`call *0x…(%rip)`，`R_X86_64_RELATIVE`）间接调用，仅查 `call rel32` 为零不代表未调用。凡给出负结论，须先用已知阳性槽（如 `0x9bac98`）验证扫描器有效。
- **`panic::Location` 归属**：位于 `.data.rel.ro`，必须解析 `.rela.dyn` 重定位还原文件名与行号（自校验：解析器 `0x4ed670` 应落 `src/math_function.rs`；求值器 `0x4eb9d0` 与 `0x4eb920`、`0x4ebbe0` 共享 `184:24` 的定位槽，详见 `re/docs/06-verification.md` §512）。保持 `Cargo.toml` 与 `src/` 位于仓库根，确保 `rustc` 编译出的 `Location` 路径与原版 `src/<module>.rs` 完全一致。
- **三处静默不生效陷阱**：
  1. 增删 `.gd` / `.gdextension` 后未运行 `godot --headless --path client --import`；
  2. `cargo build` 后未将新的 `libgw2_rebuild.so` 复制覆盖 `client/libgw2_rebuild.so`；
  3. 仓库根残留旧的 `target/debug/examples/serve_match`。
- **回放帧采集硬闸**：`re/tools/frame_capture.py --flow replay` 必须携带 `--seed-replays`，否则两侧均停在空列表黑屏，产生虚假的 `0 px` 差异。
- **冻结语料只读**：三轴基线基于 `.reference/replays/gw2-replays-snapshot/replays`（401 份回放 + `MANIFEST.tsv` + `SHA256SUMS`，共 403 条目，sha256 登记在 `re/fixtures/guardrails.json`）。严禁混入新回放，新样本须另放目录。
- **worktree 与 `/tmp` 隔离**：每棵 worktree 必须使用独立的 `CARGO_TARGET_DIR`，共用会导致增量编译静默跳过或测试计数漂移。`/tmp` 为逐命令 tmpfs，跨命令临时文件请放入 `.agent-work/`（且勿在正式文档中引用 `.agent-work/` 路径）。

## 5. 提交前检查（强制）

修改代码或文档后，提交前必须在本机实跑以下校验：

1. **单元测试与 GDExtension 构建**：
   ```bash
   export CARGO_HOME=$PWD/.reference/cargo-home
   export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target

   cargo test --offline
   cargo test --offline --features gdext-bindings
   ```
2. **重跑五份派生台账**：若修改了 `src/`，必须重跑并同步提交以下生成物（需要 `capstone` 的脚本请用 `.reference/venv/bin/python`）：
   ```bash
   .reference/venv/bin/python re/tools/coverage_matrix.py
   python3 re/tools/function_coverage.py
   .reference/venv/bin/python re/tools/global_triage.py --denom-outside
   python3 re/tools/impl_audit.py
   python3 re/tools/shared_entries.py --write
   ```
   并校验：`coverage_matrix.py --check`、`function_coverage.py --check`、`global_triage.py --denom-outside --check-ledger`、`impl_audit.py --check`、`shared_entries.py --check` 与 `check_status.py`。
3. **文档结构与引用校验**：若修改了文档或 `re/docs/guide/`，必须通过：
   ```bash
   python3 re/tools/docsec.py check re/docs/06-verification.md
   python3 re/tools/docsec.py check re/docs/16-client.md
   python3 re/tools/check_doc_refs.py
   python3 re/fixtures/guide_debt_recount.py --check
   ```
4. **三轴回放护栏**（修改对局/物理/结算逻辑时必须分别运行并分别汇报轴名与结果）：
   ```bash
   R=.reference/replays/gw2-replays-snapshot/replays
   cargo run --release --offline -q --example replay_attrib -- --dir $R --drive fire  --policy default --json .agent-work/f.jsonl
   cargo run --release --offline -q --example replay_attrib -- --dir $R --drive batch --policy default --json .agent-work/b.jsonl
   cargo run --release --offline -q --example batch_conv    -- --dir $R --policy strict --drive batch
   ```
   涉及客户端改动时，同步运行 `client/tools/*.gd` 全部检查脚本。
5. **汇报纪律**：禁止只凭 `cargo test` 通过即宣布完成；禁止只报数字不带驱动轴名、口径与可复跑命令；禁止未在本机复算即把数字直接写入文档。

## 6. Git 提交与推送规范

- **分支**：可直接在 `master` 或特性分支（当前工作分支 `gemini`）工作，提交前须通过 §5 校验。
- **推送命令**（绕过本机 ssh 配置权限问题）：
  ```bash
  GIT_SSH_COMMAND="ssh -F /dev/null" git push origin gemini
  ```
- **提交作者**：统一使用全局 git 配置（`Cmd-GZ <newsupergodg@gmail.com>`），禁止使用 `git -c user.name=...` 或环境变量覆盖提交者信息。
- **双仓隔离**：上游 `Cmd-GZ/graphwar2-analysis` 与本仓库 `Cmd-GZ/graphwar2-rebuild` 互不包含，本仓库内容不得提交至上游。

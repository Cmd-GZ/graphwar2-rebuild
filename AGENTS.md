# AGENTS.md — gw2-rebuild 仓库开发与审查约定

## 0. 项目目标与六条核心标准

**最终目标：还原出 Graphwar II 的源代码。**
本工程不是“造一个能玩的替代品”或“第三方开源重写”；构建行为一致的二进制只是中间步骤，**文件、模块、函数边界与数据结构与原版对齐**才是终点。文档需要同时服务于分析游戏机制与撰写攻略，因此清晰准确的说明与代码同等重要。

1. **所有原版模块都在复原范围内**：原版 Linux `libgraphwarrust.so` 包含 **13,503** 个函数（Ghidra `.text` 侧 **13,263** 个）、**82 个模块**（以未 strip 的 Android 2.0.60 `.symtab` 为准：`66 scope=graphwar + 16 scope=other`）。界面细节（如准备圈、弹窗尺寸、图标底色）均属于原版 Rust 控制器源码的一部分，不是可忽略的外观细枝末节。
2. **进度按原版分母计算，不按测试条数计算**：`cargo test` 与客户端 `selftest` 仅作回归保护，不构成复原证据。按原版分母分别报告模块归属、起点指认、源码边界与行为证据。指认率的适用范围见 `docs/00-status.md` §2.1。
3. **结论必须标注四档证据等级**：`逐位`（与真二进制逐字节/逐位对拍）/ `观测`（反汇编地址、真实报文、真机渲染帧）/ `推断`（有间接依据但未证，必须写清缺口）/ `未知`。严禁将推断写成确定结论，诚实标明未知优于强行凑数。
4. **`client/` 控制器层已完成原版化切换，但源码级复原仍以 Rust 函数分母为准**：原版界面控制器全部位于 Rust `.so` 中（`graphwar_root_node`、`play_screen_control`、`entity_drawer`、`player_screen_control` 等）；原版 `.pck` 内的 105 个 `.gdc` 仅含小控件与 AdMob 插件。经过 Wave 2–4 切换，**`client/scenes/main.tscn` 已与 `recovered-src/main.tscn` 逐字节一致、`client/src/` 中的 GDScript 仅保留回收的原版视图脚本 `views/*.gd`（0 份仿制 GDScript 控制器或外壳脚本），全部 15 屏与四模式 60 Hz 运行时均由原版同名 Rust 控制器驱动**（C-15 已关闭）。切勿将客户端可运行或整端切完等同于全部 13,503 个原版函数复原完成——函数级缺口仍以 `fixtures/function_coverage.tsv` 与 `docs/161-manager-gaps.md` 为准。
5. **外部物证裁判原则**：每项行为必须指向反汇编地址、真实报文或真机渲染帧，否则不得标注为“已复原”。测试断言由实现者自行编写时只能证明自洽，不能证明与原版等价。
6. **文档保持真实同步**：发现文档存在过时描述或与代码/台账不符时，应就地修正；无法当场裁决的冲突登记至 `docs/CONFLICTS.md`。

## 1. 四条基本规则

1. **证据分层**：
   - **主证据**：原版指令与常量数据。明确核对常量位型、执行结果或报文字节一致时，对所比字段标 `逐位`。
   - **观测证据**：反汇编中的控制流、真实抓包、回放语料、真机渲染帧（`观测`，结论限于所见路径和样本）。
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
client/         Godot 4.7 客户端（入口 `scenes/main.tscn`、`name_label.tscn`、`scenes/screens/` 下的 20 份场景与 `src/views/*.gd` 44 份原版视图已回收；全部界面与四模式由 Rust 控制器驱动，`client/src/` 零仿制控制器，见 §0.4）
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

- **地址空间**：仓库文档、`analysis/funcstarts_ghidra_va.pkl` 与 `tools/` 输出中的地址统一为 **ELF vaddr（= RVA）**，frida 下断为 `base + RVA`。Ghidra/REA 反编译文本中的 `FUN_` / `_DAT_` 地址等于 `vaddr + 0x100000`，换回本仓库地址时减去 `0x100000`。
- **函数指针派发**：Rust 大量通过 GOT 槽（`call *0x…(%rip)`，`R_X86_64_RELATIVE`）间接调用，仅查 `call rel32` 为零不代表未调用。凡给出负结论，须先用已知阳性槽（如 `0x9bac98`）验证扫描器有效。
- **`panic::Location` 归属**：位于 `.data.rel.ro`，必须解析 `.rela.dyn` 重定位还原文件名与行号（自校验：解析器 `0x4ed670` 应落 `src/math_function.rs`；纯计算函数如求值器 `0x4eb9d0` 无 panic 点则无锚）。
- **三处静默不生效陷阱**：
  1. 增删 `.gd` / `.gdextension` 后未运行 `godot --headless --path client --import`；
  2. `cargo build` 后未将新的 `libgw2_rebuild.so` 复制覆盖 `client/libgw2_rebuild.so`；
  3. 仓库根残留旧的 `target/debug/examples/serve_match`。
- **回放帧采集硬闸**：`tools/frame_capture.py --flow replay` 必须携带 `--seed-replays`，否则两侧均停在空列表黑屏，产生虚假的 `0 px` 差异。
- **冻结语料只读**：三轴基线基于 `.reference/replays/gw2-replays-snapshot/replays`（401 份回放 + `MANIFEST.tsv` + `SHA256SUMS`，共 403 条目，sha256 登记在 `fixtures/guardrails.json`）。严禁混入新回放，新样本须另放目录。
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
2. **重跑四份派生台账**：若修改了 `src/`，必须重跑并同步提交以下生成物（需要 `capstone` 的脚本请用 `.reference/venv/bin/python`）：
   ```bash
   .reference/venv/bin/python tools/coverage_matrix.py
   python3 tools/function_coverage.py
   .reference/venv/bin/python tools/global_triage.py --denom-outside
   python3 tools/impl_audit.py
   ```
   并校验：`coverage_matrix.py --check`、`function_coverage.py --check`、`global_triage.py --denom-outside --check-ledger` 与 `impl_audit.py --check`。
3. **文档结构与引用校验**：若修改了文档或 `docs/guide/`，必须通过：
   ```bash
   python3 tools/docsec.py check docs/06-verification.md
   python3 tools/docsec.py check docs/16-client.md
   python3 tools/check_doc_refs.py
   python3 fixtures/guide_debt_recount.py --check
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

- **分支**：可直接在 `master` 或特性分支工作，由协作者自行决定；提交前须通过 §5 校验。
- **推送命令**（绕过本机 ssh 配置权限问题）：
  ```bash
  GIT_SSH_COMMAND="ssh -F /dev/null" git push origin master
  ```
- **提交作者**：统一使用全局 git 配置（`Cmd-GZ <newsupergodg@gmail.com>`），禁止使用 `git -c user.name=...` 或环境变量覆盖提交者信息。
- **双仓隔离**：上游 `Cmd-GZ/graphwar2-analysis` 与本仓库 `Cmd-GZ/graphwar2-rebuild` 互不包含，本仓库内容不得提交至上游。

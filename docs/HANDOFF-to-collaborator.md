# 接手说明 —— 给新协作者

> 写于 2026-11-29 19:50（round 14 收尾）。**先读 `AGENTS.md` 的 §0，再读 `docs/HANDOVER.md`（现在的数 / 已关掉的路 / 还剩什么 / 纪律）。**
> 这份文件只回答"我现在接过来该做什么、坑在哪"。

## 1. 仓库现在是什么状态（一句话）

`master` 干净、可构建、门槛全绿；**函数级招牌 = `350/426 = 82.2%`**（分母剔掉 na）；
`docs/06` 有 **184 节**，最新一节是 §184；**没有未合并的分支**。

## 2. 五个数必须分开报（`python3 tools/function_coverage.py --stats` 一次打全）

| 口径 | 现在 | 含义 |
|---|---|---|
| **A**（分母 527） | `350/527 = 66.4%` | 含 na 的保守数（分母把标准库/宏产物也算成我们的缺口） |
| **B**（分母 426） | **`350/426 = 82.2%`** | **招牌数**（分子分母同口径剔 na） |
| B′（分母 433） | `350/433 = 80.8%` | 区间下界 |
| **D_A**（分母 527+132=659） | `350/659 = 53.1%` | 把 **527 之外**的真实源码函数也算进分母 |
| 严格 1:1 | 实测 `261/527 = 49.5%` · 上限 `280/527 = 53.1%` | 真名 + **impl 类型也对上**；⚠️ 旧的 289 已作废（那是"只判 impl 非空"的宽松算法） |

**为什么会有四个数**：527 这个分母是用 `panic::Location` 建的，**体内没有 Location 的原版函数永远进不了分母**
（实测这类"分母外"源码函数有 **132 组 / 194 条机器码**，见 `fixtures/denom_outside.tsv`）。

## 3. 接手后按优先级做（详见 `docs/HANDOVER.md` 七、1–9）

1. **⚠️ 第一优先：清账 12 条"假抬"** —— `fixtures/impl_mismatch_fake.tsv`。这 12 条现在算在分子里，
   但落点**根本不是那个原版函数**（例 `0x476730` 的落点注释自承"本层还没有那些模块"）。
   清掉后 **A 66.4→63.9%、B 82.2→79.1%**（掉 2.8 pp）—— **那是去掉虚报，不是退步**。
2. 按 `fixtures/impl_mismatch.tsv` 的 T1/T2/T4 搬码（5 个自由函数包进已有 impl、两条类型改名、落点列登记）。
3. F3「缺边界」只剩 6 条真目标（`docs/06` §183 有逐条"缺什么"）。
4. 分母外 real-missing 4 条（`docs/06` §182）。
5. 攻略手册 C 类剩 94 推断 + 71 未知，**70 条的出路是"补样本 + 补运行时观测"而不是再读反汇编**。

## 4. 规矩（不遵守会出真事故，都是踩出来的）

| 规矩 | 为什么 |
|---|---|
| **所有分支都走 `tools/merge_agent.sh`** | 手工 `git merge` 出过 **5 次** `docs/06` 事故（吞正文、幽灵节、冲突标记提交进 master）。merge 跑过之后就只剩"提交"，**绝不再手工合一次** |
| **三份生成物必须在自己的分支里重跑** | `docs/coverage-matrix.tsv` / `fixtures/function_coverage.tsv` / `fixtures/denom_outside.tsv`。它们是从 `src/` 掉下来的，不重跑就互相打架。`merge_check.py` 四件套会自动抓（第三份是 T137 新加的只读闸） |
| **不在注释里写裸地址** | 会让 `function_coverage.py` 的 P2 判据**假抬**（已咬 7 次）。要留证据就写"函数名 + 夹具行号" |
| **不为了数字好看放宽判据** | 本项目唯一标准是"源码级还原"。宁可交"做不到"，不许把推断写成结论 |
| **401 份冻结回放只读** | 动了快照 ⇒ 三轴数字全变 |
| **每个 worktree 用自己的 `.cargo-target`** | 共用会让 `cargo test` 条数漂（实测 1636 / 1640 / 1666 三种读数） |
| **`client/` 不是原版源码** | 原版控制器在 Rust 里；`client/src/screens/*.gd` 是仿制品，流程/时序基本没证据 |

## 5. 常用命令

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target   # 必须单独一行
export HOME=$PWD/.agent-work/fakehome                        # selftest 需要可写 HOME
export GODOT=$PWD/.reference/godot/Godot_v4.7.2-stable_linux.x86_64

cargo test --offline                                  # 基线 1875 / 0 / 1 ignored
cargo test --offline --features gdext-bindings         # 基线 2042 / 0 / 1
python3 tools/function_coverage.py --stats             # 四口径一次打全
python3 tools/coverage_matrix.py --check
python3 tools/boundary_audit.py --check                # 含 FDE 起点闸门
python3 tools/function_coverage.py --check             # C1/C2/C3 + M1–M8 三道闸
python3 tools/docsec.py check docs/06-verification.md
python3 tools/check_doc_refs.py
.reference/venv/bin/python tools/global_triage.py --denom-outside --check-ledger   # 台账新鲜度（只读，~11 s）
python3 tools/merge_check.py --branch agent/<topic> --base master --no-report      # 合并前机器检查
```

## 6. 这个项目最反直觉的一条

**"报告说 X，那就当 X"是明令禁止的。** 这一程里：
- 有 agent 声称"两个模块零缺口"，实测是 48 条 = 2 个真源码函数；
- 有 agent 声称"缺口 34 条"，实测 29 条是宏产物；
- 我自己三次判断被 agent 实测纠正（"网络不通"其实通、"没有同时回合样本"其实有 31 份、"招牌会下降"其实只降 0.06pp）。

⇒ **凡是数字，自己跑一遍再引用。** 凡是负结论（扫不到/零调用/没有写入者），先做正对照证明扫法有效。

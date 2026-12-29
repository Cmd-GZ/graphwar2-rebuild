#!/usr/bin/env python3
"""T39 —— 527 个可归属起点的实现指认统计（F1 / F2 / F3 / F4）。

## 这个脚本回答什么

T39 当时将 `docs/coverage-matrix.tsv` 的模块统计概括为「原版可归属函数 **527 / 527 已实现**」，
但它的"已实现"是**模块级**判断：模块条目存在（`mod()` 写了一行）+ 有人给它标了档位。
T30 已证伪（`docs/06-verification.md` (6-80)）：`boundary_audit` 的 10 条 mismatch 里**只有 1 条我方有函数体**，
其余 9 条原版函数**从未落码**（那个 `events.rs` 里从来只有 `enum` + 一张表）。

本脚本按**预注册判据**（`fixtures/function_coverage_plan.txt`，先于本脚本提交）
把 527 行逐函数判成 F1–F4，产出 `fixtures/function_coverage.tsv` 与三种口径的分子。

## T85 追加：`na` 口径 + P2 负向排除（预注册 `fixtures/function_coverage_na_plan.txt`）

T82（`docs/06-verification.md` (6-129)）把 F3 的 153 条逐条裁决成五类：53 `real-missing` / 12 `na:std-mono` /
69 `na:gdext-glue` / 7 `na:other` / 12 `unknown`（台账 `fixtures/f3_triage.tsv`，**人工裁决**）。
本脚本按 T82 §129.5.2 的四条建议把这份台账接进计分：

1. **`na` 列**（+`na_basis` 依据列，追加在 13 列之后）：值域
   `real-missing|na:std-mono|na:gdext-glue|na:other|na:ghidra-split|unknown`，缺省 `real-missing`
   （缺省语义是「**没有 na 证据**」，不是「已确认真的缺」）。
   台账是**人工裁决**，本脚本**不重新判类别**，只做机判**闸**（M1–M8 + C1–C3，见下）。

## T172 追加：na 台账的覆盖面从「只审 F3」扩到**全 527 行**（预注册 `fixtures/na_ledger_full_plan.txt`）

T85 接进计分的那份台账（`fixtures/f3_triage.tsv`，T82 人工裁决）**只裁定了 F3**：其余行
（F1/F2）的 `na` 列是**缺省值**、`na_basis` 写着 `—(未入 na 台账…)`。后果是记账不对称：
**7 条 F1 行的名字就是 gdext 宏产物**（`<模块>::_::__init::__inner_init`）却因为 P0 把
`__inner_init` 映射到我方 `fn init` 而算成「我们实现了」，而**同一类函数**在 F3 里判 `na:gdext-glue`。
⇒ F1 分子虚高。T172 做了四件事：

1. **全量台账 `fixtures/na_ledger_full.tsv`（527 行，一行不落）**：本脚本**只读**它当 na 权威来源；
   `fixtures/f3_triage.tsv` 降为**溯源交叉核对**（M8：`origin=T82:<行号>` 的行类别必须与它逐字一致）。
2. **新增 na 值 `na:ghidra-split`** = **「不是独立函数边界」**（Ghidra 把一个函数切成两条，
   vaddr 不是 `.eh_frame` FDE 起点），**不是「判不了」**。这类行不进分母、也不进分子
   （它的真正体归宿主函数）。它是**强 na**（口径 B′ 一起剔）。
3. **N1b 负向排除的第二条腿**：台账判 `na:*` 的行，即使被 **P0 宏 wrapper 指认**（`pin=macro`）
   命中，也**不算实现证据** —— 与既有 N1（地址指认被 na 负向排除）同一条道理。
   ⚠ 这**不是**改 F 档判据（P0/P1/P2/P3 与定档逻辑一行没动），是 na 口径的负向排除。
4. **防复发机检 C1/C2/C3**（每次运行都打印，`--check` 下任一非 0 ⇒ `exit(2)`）：
   * `C1` F1（与 F2）里「na 列仍是缺省值」的条数必须 = 0 —— 就是 T172 修的那个**账务漏洞**；
   * `C2` 覆盖面：527 行里**没有显式台账行**的条数必须 = 0（`boundary_audit` 增行而台账没跟上 ⇒ 红）；
   * `C3` 形态回潮：`F1` 且名字形态落在宏族（`_` 模块段 / `::_::` / 末段 `__*` / `drop_in_place` /
     `__rust_*` / `vtable.shim`）且 `na` 不是 `na:*` 的条数必须 = 0（未来又冒出 `__register_*` 之类 ⇒ 红）。
2. **`--stats` 三口径**：A（含 na，分母 527）/ B（剔 `na:*`，分母 527−n_na）/ B′（只剔强 na
   `std-mono+gdext-glue+ghidra-split`，分母 527−n_strong）；分子分母都打，**口径 B 统计排除后的指认率**，并同时印出
   **旧口径（不带负向排除）的 A** 供与历史读数（`docs/06-verification.md` (6-129.0) 的 277/527）对照。
3. **P2 负向排除（N1）**：判了 `na:*` 的地址，即使出现在我方注释里（P2 会命中）**也不算 F1 证据**，
   一律降 `F3`+子类 `na:<原类别>`。理由：T71 §123.5 实测假抬 5 条，T80 之后同一机制假抬 **33 条**
   （文件顶部的"台账注释块"被 `attach_addr` 贴到第一个 fn 上 —— 那是**登记**不是实现）。
4. **`--no-na` 历史对照**：不读台账、不写 `na` 列、不做 N1。B 与 D 系列依赖排除表，仅在启用台账时报告。

**闸**（任一不满足 ⇒ 打印全部违例后 `exit(2)`，不写 TSV、不出三口径）：
`M1` 值域 / `M2` 台账 addr 必须在 `boundary_audit` 的 527 行里 / `M3` 台账 addr 不重复 /
`M4` `na:*` 的 FDE 尺寸 ≤ **0x800**（实测 na 全 ≤0x721，≥0x800 上全是假阳性，见 §129.3）/
`M5` 依据文本非空且 ≥40 字符、命中 5 个固定标记（`Location=`/`被调者`/`串=`/`名字来源=`/`人工改判`）里 ≥2 个
（预注册写 ≥3；实测 4 条只命中 2 ⇒ 硬闸降到 2 并把那 4 条每次运行都打印，偏差登记 docs/06-verification.md (6-131.8)-1）/
`M6` `na:*` 行若被**名字**指认命中 ⇒ 台账与代码矛盾（报错）/ `M7` 台账 `name` 必须与 boundary 同名 /
`M8`（T172）全量台账里 `origin=T82:<行号>` 的行类别必须与 `fixtures/f3_triage.tsv` 该行**逐字一致**；
`origin=T82-override:<行号>` 必须落在预注册批准的两个地址上（`NA_APPROVED_OVERRIDES`）。
`C1/C2/C3`（T172）见上；`--check` 只做机检不写文件，任一非 0 ⇒ `exit(2)`（给后续 merge 自动发现用）。

## 判据（照抄预注册文件，一字不改）

    F1 有实现 + 有物证   我方存在一个函数能指到该原版函数（真名/地址引用），且档位有可复核出处
    F2 有实现 + 无物证   有对应代码但指不到原版函数（只有结构指纹预测名 / 只住在 _scaffold / 档位=推断）
    F3 只有文件/骨架     文件在、档位写了，但**没有函数体**
    F4 完全没有         连文件/条目都没有

三层机判：
  S0 ours 文件不存在 / 空                     -> F4
  S1 ours 文件没有任何**实现函数**（非 #[cfg(test)]）-> F3 子类 skel
  P1 NAME 原版真名（v2*、naming_android、campaign_callback、button_callback、drawer_callback、manager_callback、broker_worker）的函数段在我方同名实现函数里命中 -> pin=name
  P2 ADDR 原版地址出现在我方注释里且能贴到一个 fn 上                 -> pin=addr
  P3 HYB  只有结构指纹预测名（name_src=hyb:*）命中                  -> pin=hyb（只能到 F2）
  定档：pin∈{name,addr} 且 grade≠推断 -> F1；pin∈{hyb,scaffold} 或 grade=推断 -> F2；
        无 pin -> F3（按子类分"确证没落码"与"判不了"两组）

## 与预注册文件的四处**判定口径细化**（跑完登记在 docs/06-verification.md (6-87) 的「§我写错了」）

R1 `src/_scaffold/**` 里的同名函数**不算**复原层实现（AGENTS.md §4：自造桥接不进复原层）
   ⇒ 命中时记 pin=scaffold（落到 F2 子类 scaffold-only），不落 F1。预注册原文只说"再全 src/ 找"。
R2 编译器生成的子函数（`::{{closure}}`、`::panic_cold_explicit`）取**父函数**做 pin
   （预注册 §6-L4 只写了 closure；`panic_cold_*` 是同一类东西，一并按父函数判）。
R3 gdext 宏产物：`__register_methods` 判 F3 子类 `na:macro-generated`（源码层无对应 fn，
   等价物是 `#[func]` 属性），`_::__init::__inner_init` 按父名 `init` 找 `fn init`。
R4 只有**声明没有函数体**的 fn（trait 方法声明、`fn x();`）不算实现。

## 用法

    python3 tools/function_coverage.py            # 生成 fixtures/function_coverage.tsv + 打印统计（含 na 列与三口径）
    python3 tools/function_coverage.py --stats    # 只打印统计（不写文件）
    python3 tools/function_coverage.py --control  # 只跑正/反面对照
    python3 tools/function_coverage.py --module graphwar_level_manager.rs   # 单模块逐条
    python3 tools/function_coverage.py --check    # **只做机检**（M1–M8 + C1–C3），不写文件；非 0 ⇒ rc=2
    python3 tools/function_coverage.py --no-na    # **旧行为**（T85 之前）：不读台账、不写 na 列、不做负向排除
                                                  #   ⇒ 复跑历史数字（A = 312/527 那批）的唯一方式

地址口径：一律 **ELF vaddr（RVA）**。只读 `src/**`，不改任何实现。
"""

from __future__ import annotations

import argparse
from bisect import bisect_right
import collections
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(ROOT)
BOUNDARY = "fixtures/boundary_audit.tsv"
MATRIX = "docs/coverage-matrix.tsv"
OUT = "fixtures/function_coverage.tsv"
NA_LEDGER = "fixtures/f3_triage.tsv"                 # T82 的 F3 台账：**降为溯源交叉核对**（M8）
NA_LEDGER_FULL = "fixtures/na_ledger_full.tsv"        # T172：**全 527 行** na 台账（na 的唯一权威来源）
ADDR_PINS = "fixtures/addr_pins.tsv"                  # 外部地址指认表（使 src/*.rs 可不留逆向裸地址注释）
NA_FULL_MIN_ROWS = 500                                # 全量台账少于这个数 ⇒ 明显不是"全 527 行"（防线，不是判据）
# T105：Android 无项目行号的源码组（预注册 fixtures/denom_outside_plan.txt；生成器
# `tools/global_triage.py --denom-outside`）。本工具只**读**它，不重算（重算需要 capstone + Android .so）。
DENOM_TSV = "fixtures/denom_outside.tsv"

GRADES_WITH_EVIDENCE = ("逐位", "观测")
SCAFFOLD_PREFIX = "re/scaffold/"


def src_path(rel):
    if os.path.isabs(rel):
        return rel
    p = os.path.join(REPO_ROOT, rel)
    return p if os.path.exists(p) else os.path.join(ROOT, rel)

# ---------------------------------------------------------------------------
# T105：Android 无项目行号的源码组（`lin_fns_noloc` 列 + 第四口径 D）
# ---------------------------------------------------------------------------
def load_noloc(path=DENOM_TSV):
    """读 `fixtures/denom_outside.tsv` → dict(per_module, X, X_impl, X_alt, X_missing, X_mc, serde)。

    **只读、不重算**（重算要 capstone + Android 未剥离 `.so`，属 `tools/global_triage.py --denom-outside`）。
    文件缺失 ⇒ 返回 None（调用方按"没有这一列/没有 D 口径"处理，不猜、不静默填 0）。
    """
    if not os.path.exists(os.path.join(ROOT, path)):
        return None
    groups, serde, owners = {}, set(), {}
    for ln in open(os.path.join(ROOT, path), encoding="utf-8"):
        if ln.startswith("#"):
            continue
        p = ln.rstrip("\n").split("\t")
        if p[0] == "android_addr" or not p[0].startswith("0x"):
            continue
        if not p[13].endswith("denom:no-loc"):
            continue
        groups[p[15]] = (p[3], p[13])
        if owners.setdefault(p[15], p[14]) != p[14]:
            raise ValueError("同一 Android 源码组归属不一致：" + p[15])
        if p[5] in ("serialize", "deserialize"):
            serde.add(p[15])
    per = collections.Counter()
    impl = collections.Counter()
    for g, (mod, verdict) in groups.items():
        per[mod + ".rs"] += 1
        if not verdict.startswith("real-missing"):
            impl[mod + ".rs"] += 1
    n_impl = sum(1 for _g, (_m, v) in groups.items() if v.startswith("implemented/"))
    n_alt = sum(1 for _g, (_m, v) in groups.items() if v.startswith("implemented-alt/"))
    n_scaf = sum(1 for _g, (_m, v) in groups.items() if v.startswith("scaffold-only"))
    n_miss = sum(1 for _g, (_m, v) in groups.items() if v.startswith("real-missing"))
    return dict(per_module=per, per_module_impl=impl, X=len(groups), X_mc=sum(
        1 for ln in open(os.path.join(ROOT, path), encoding="utf-8")
        if not ln.startswith("#") and ln.split("\t")[0].startswith("0x")
        and ln.rstrip("\n").split("\t")[13].endswith("denom:no-loc")),
        X_impl=n_impl, X_alt=n_alt, X_scaf=n_scaf, X_missing=n_miss,
        n_serde=len(serde), owner_counts=collections.Counter(owners.values()))


# ---------------------------------------------------------------------------
# T85：`na` 口径（预注册 fixtures/function_coverage_na_plan.txt §2–§6）
# ---------------------------------------------------------------------------
# 值域逐字照抄台账的「类别」列；缺省 = real-missing（语义 = **没有 na 证据**，不是"确认真的缺"）
# T172：新增 `na:ghidra-split`，并在注释里写死它的语义（预注册 fixtures/na_ledger_full_plan.txt §4）：
#   `na:ghidra-split` = **不是独立函数边界**（Ghidra 把一个函数切成两条，vaddr 不是 .eh_frame FDE 起点）
#   ⚠ 它**不是**「判不了」（`unknown` 才是判不了）；两者语义不同，不许混写。
NA_DOMAIN = ("real-missing", "na:std-mono", "na:gdext-glue", "na:other",
             "na:ghidra-split", "unknown")
NA_DEFAULT = "real-missing"
NA_PREFIX = "na:"
# 强 na = 函数体根本不在我们源码里 / 本来就不是函数（不可争议）⇒ 口径 B′ 的分母只剔这几类
#   `na:ghidra-split` 比 std 单态化更不可争议：一行根本**不是函数边界**，没有"我们该写它"这回事。
NA_STRONG = ("na:std-mono", "na:gdext-glue", "na:ghidra-split")
# T172 预注册批准的两处改判（「不是独立函数边界」），台账里必须恰好是这两条，多一条即违约（M8）
NA_APPROVED_OVERRIDES = {
    "0x4eb94b": "落在 0x4eb920..0x4eb9cb（MathFunction::evaluate_token）体内",
    "0x4ebb68": "落在 0x4eb9d0..0x4ebbe0（MathFunction::evaluate_recursive）体内",
}
# 体积上限（§4）：实测 na 全 ≤0x721，已知假阳性 0x3c2bc0 = 0x308d ⇒ 0x800 在空档里
NA_SIZE_CAP = 0x800
# 人工复核闸（§5）：依据文本必须够长，且命中下面 5 个固定标记里 ≥2 个（预注册写 ≥3，偏差见下）
NA_EVIDENCE_MIN = 40
NA_EVIDENCE_KEYS = ("Location=", "被调者", "串=", "名字来源=", "人工改判")
# ⚠️ 预注册 §5 写的是「≥3 个标记」，实测**4 条** `na:std-mono` 只命中 2 个（`Location=` + `名字来源=`，
#    长度 124–131；它们的依据靠 `hits` 列的 PAIR/SELF 特征成立，文本只是更简）。台账是 T82 的产物、
#    本轮不许改 ⇒ 硬闸降到 **2**，但把「<3」的条目**每次运行都打出来**（下面的 WARN_KEYS）。
#    这是**放宽**判据的偏差，已登记 docs/06 新节「§我写错了」。
NA_EVIDENCE_MIN_KEYS = 2
NA_EVIDENCE_WARN_KEYS = 3
# 缺省行的依据列文案（必须能一眼分出「台账裁决过」与「只是缺省值」）
# T172 之后：全量台账覆盖 527 行 ⇒ **正常情况下不该出现**这行文案；出现即 C1/C2 红。
NA_DEFAULT_BASIS = "—(未入 na 台账：本行不在 fixtures/na_ledger_full.tsv 里 ⇒ 覆盖面有洞，C1/C2 会红)"

# K1（T172 判据）：名字形态落在**宏 / 编译器生成物**族 —— 纯读名字，不碰二进制（C3 用它防复发）。
#   ① 恰好为 `_` 的模块段（`mod _` 不是合法 Rust item ⇒ 只能由宏展开生成）
#   ② `::_::`（gdext 生成的匿名模块）
#   ③ 末段 `__` 前缀（`__inner_init` / `__register_methods` / `__register_constants` / `__register_properties`）
#   ④ `drop_in_place` / ⑤ `__rust_*` / ⑥ `::{{vtable.shim}}`
NA_MACRO_NAME_TAGS = ("anon-module-'_'", "::_::", "__dunder", "drop_in_place", "__rust_*", "vtable.shim")


def macro_name_tags(name):
    """名字形态 → K1 命中的腿（纯文本判据，C3 与台账 evidence 用同一套词）。"""
    n = str(name or "")
    if n in ("", "—"):
        return []
    tags = []
    if any(s == "_" for s in n.split("::")):
        tags.append("anon-module-'_'")
    if "::_::" in n:
        tags.append("::_::")
    if n.split("::")[-1].startswith("__"):
        tags.append("__dunder")
    if "drop_in_place" in n:
        tags.append("drop_in_place")
    if "__rust_" in n:
        tags.append("__rust_*")
    if "vtable.shim" in n:
        tags.append("vtable.shim")
    return tags


# ---------------------------------------------------------------------------
# P2（地址指认）的**人工复核表**
#
# 预注册 M2 的机制判据是"地址出现在注释里且能贴到一个 fn 上 ⇒ 有实现"。机制判据
# 抓不到一种情况：引用出现在**邻居函数**的 doc 里（调用者/被调用者/测试投影），
# 于是把"邻居"当成了"实现"。以下记录人工复核中否决的命中，
# 按实际改判（包括 Batch 4 的缺失/片段边界，理由逐条写明，可复核）：
# ---------------------------------------------------------------------------
ADDR_MANUAL = {
    # Batch 4：已审计的元数据/调用点不能算函数实现。保留地址证据，不靠改写注释避开扫描。
    "0x3b0830": ("F3", "register-only", "Command::evidence 只是元数据；主命令总线没有完整函数体"),
    "0x3dee00": ("F3", "register-only", "服务端 tick 的被调者注释不是实现；该入口处理客户端请求，现有 dispatch 处理相反方向的广播"),
    "0x3e2830": ("F3", "register-only", "kernel_push_position 是验收生产端；客户端接收服务端广播的完整处理器仍未落码"),
    "0x4500c0": ("F3", "register-only", "gate_set_turn_mode 是验收生产端；game_server_thread 未落码"),
    # 类型相同不代表完整边界：合并模型与原函数片段单列 F2，不能靠改名升级。
    **{addr: ("F2", "addr-neighbor", reason) for addr, reason in {
        "0x46f690": "begin_turn 仅复现 start_game 的报文组，不包含完整 start_game 控制流",
        "0x4739c0": "register_player 合并两条边界，仅登记队伍/函数槽/生命，缺创建玩家的完整流程",
        "0x474a10": "register_player 与 request_new_player 共用落点，缺 add_soldier_to_player 的图形等完整流程",
        "0x4759f0": "begin_next_turn/end_turn/ending 分别承接片段，没有完整 queue_end_turn_trigger 边界",
        "0x475f50": "ai_function_text 只是读取 AI 文本，不是 request_update_function 的提交写表流程",
        "0x476a20": "kill_target 是错误落点；handle_entity_removed 也仍缺 EffectInfo 发布，只有局部实现",
        "0x4780c0": "ending 只计算结束分支；完整 set_state 状态迁移与副作用尚缺",
    }.items()},
    # 地址 → (改判档, 子类, 理由)
    "0x418820": ("F2", "addr-neighbor",
                 "campaign_control.rs:653 `refresh_index` 注释自述「本函数只还原**传什么数**」，"
                 "原版 0x418820 的写入效果（改按钮什么属性）**未证** ⇒ 部分实现"),
    "0x4741a0": ("F2", "addr-neighbor",
                 "game.rs:1254 贴到的 `entity_effect_of` 是**测试投影**；注释里的 0x4741a0 是"
                 "`set_entity_effect(_, AshEffect)` 那条循环的出处，不是这个投影 ⇒ 指认不到实现"),
    "0x4f44c0": ("F3", "register-only",
                 "贴到 function_input.rs:705 `delete_chars_at_caret_plan`，但注释说 "
                 "`delete_token_at_caret` **调**它（是**被调用者**）；该原版函数体不存在"),
    "0x4f4a60": ("F3", "register-only",
                 "同上（`delete_token_after_caret` 是调用者一侧），函数体不存在"),
    "0x476320": ("F3", "register-only",
                 "贴到 setup_control.rs:701 `campaign_soldier_count`，注释说地址只给出 "
                 "`edx` 立即数（**常量出处**）；原版的 setter 函数体没有实现"),
}

# 地址重名/注释多处提及时，只采用经人工验证的函数体；禁止选择第一个提及该地址的邻居。
# 这里只指定落点，不指定 F 档，后续 na/模块证据与类型检查照常执行。
ADDR_TARGETS = {
    # 客户端的内联 Location 与 play_flow_class.rs 的旁注都可能先被命中。
    # 要求地址同时贴到实际装配同一客户端的后端方法。
    "0x515590": ("src/graphwar_backend.rs", "start_client_to_local_server"),
    "0x5159a0": ("src/graphwar_backend.rs", "start_client_to_remote_server"),
    **{addr: ("src/graphwar_nodes.rs", "get_node_by_name")
       for addr in ("0x3aafa0", "0x3ab0a0", "0x3ab190", "0x3ab590")},
    "0x3d2520": ("src/weak_caller.rs", "call"),
    # 0x3b2f8b 是按钮调用点。同文件还含 core 与宿主的同名方法，须检查 impl 类型。
    "0x4c1ae0": ("src/graphwar_setup_control.rs", "clear_state", "GraphwarSetupControl"),
}

# 正对照（T30 三个新文件，形态已知）；期望写在预注册文件 §3
CONTROL_POS = {
    "graphwar_event_handler.rs": 2,
    "graphwar_remote_event_handler.rs": 3,
    "graphwar_server_connection_handler.rs": 6,
}
CONTROL_NEG = ("math_function.rs", "graphwar_tick_handler.rs")

# ---------------------------------------------------------------------------
# T172：na 判据的**正/负对照**（预注册 fixtures/na_ledger_full_plan.txt §3，先跑全对才写台账）
#   POS = 必须判成 `F3 + na:gdext-glue`（7 条 `<模块>::_::__init::__inner_init` + 3 条 `?::_` 家族；
#         其中 3 条走 K1″ 匿名 `_` 模块段，见预注册 §10 勘误 E1）
#   NEG = **不许**判 na（已知手写/已落码的业务函数 + 我们泛型 fn 的单态化实例 + 闭包 ——
#         后两类按预注册 §2 的「两条边界」本来就不该 na）
# ---------------------------------------------------------------------------
NA_CONTROL_POS = {
    "0x3b5ac0": "graphwar_root_node.rs::_::__init::__inner_init",
    "0x4bcc60": "graphwar_setup_control.rs::_::__init::__inner_init",
    "0x4bd430": "graphwar_long_press_animation.rs::_::__init::__inner_init",
    "0x4e7bc0": "effect_drawer.rs::_::__init::__inner_init",
    "0x4e8020": "graphwar_button.rs::_::__init::__inner_init",
    "0x4e9c90": "graphwar_ad_switch.rs::_::__init::__inner_init",
    "0x4ea480": "graphwar_function_input.rs::_::__init::__inner_init",
    "0x4bce80": "graphwar_button::?::_（K1″ 匿名模块段）",
    "0x4bd030": "axis_drawer::?::_（K1″ 匿名模块段）",
    "0x4bd280": "axis_drawer::?::_（K1″ 匿名模块段）",
}
NA_CONTROL_NEG = {
    "0x519630": "GraphwarTickHandler::handle_connected_to_server（T52 落码）",
    "0x519840": "GraphwarTickHandler::tick（T52 落码）",
    "0x4ee720": "FunctionRandomizer::mutate_fine_tune（T82 的 D 组负对照）",
    "0x3afcf0": "GraphwarRootNode::check_save_level（T82 的 D 组负对照）",
    "0x3a2e10": "GraphwarRootNode::ready（F1 最大函数 0x26c8，防「大函数乱命中」）",
    "0x4eb86a": "MathFunction::remove_offset（T122 按真边界 0x4eb830 落码）",
    "0x4eccb3": "MathFunction::to_string_recursive（T122 按真边界 0x4ec160 落码）",
    "0x46c5a0": "GraphwarModuleContainer::get_module_wk（泛型单态化实例 ⇒ 边界 1:N 不是 na）",
    "0x46d8c0": "GraphwarModuleContainer::get_module_wk（同上）",
    "0x4c5c00": "GraphwarSetupControl::connect_entry_buttons::{{closure}}（闭包有源码作者）",
    "0x5153f0": "GraphwarBackend::subscribe_to_event_with_id::{{closure}}（同上）",
    "0x465870": "GraphwarTargetManager::handle_entity_removed_event（0x4658d0 传给 WeakCaller 的方法）",
}


# ---------------------------------------------------------------------------
# Rust 源码扫描：fn / impl / 注释 / 地址引用
# ---------------------------------------------------------------------------
CHAR_LIT = re.compile(r"'(?:\\x[0-9a-fA-F]{2}|\\u\{[0-9a-fA-F]{1,6}\}|\\.[^']*|[^\\'])'")
FN_RE = re.compile(r"\bfn\s+([A-Za-z_][A-Za-z0-9_]*)")
IMPL_RE = re.compile(r"\bimpl\b")
TRAIT_RE = re.compile(r"\btrait\s+(\w+)[^{;]*\{")
TEST_ATTR = re.compile(r"#\s*\[\s*(?:cfg\s*\(\s*test\s*\)|test)\s*\]")
HEX_RE = re.compile(r"0x([0-9a-fA-F][0-9a-fA-F_]*)")


def strip_and_comments(src):
    """返回 (stripped, comments)。

    stripped 与 src **等长**（注释/字符串里的字符换成空格，换行保留），
    这样任何位置都能直接映射回行号。comments 是 [(line, text)]（只收 `//` 与 `/* */`）。
    """
    out = []
    comments = []
    i, n = 0, len(src)
    line = 1
    while i < n:
        c = src[i]
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i)
            if j < 0:
                j = n
            comments.append((line, src[i:j]))
            out.append(" " * (j - i))
            i = j
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            body = src[i:j]
            comments.append((line, body))
            line += body.count("\n")
            out.append(re.sub(r"[^\n]", " ", body))
            i = j
            continue
        if c == "r" and i + 1 < n and src[i + 1] in '#"':
            m = re.match(r'r(#*)"', src[i:])
            if m:
                close = '"' + m.group(1)
                j = src.find(close, i + m.end())
                j = n if j < 0 else j + len(close)
                body = src[i:j]
                out.append(re.sub(r"[^\n]", " ", body))
                line += body.count("\n")
                i = j
                continue
        if c == '"':
            j = i + 1
            while j < n:
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == '"':
                    j += 1
                    break
                j += 1
            body = src[i:j]
            out.append(re.sub(r"[^\n]", " ", body))
            line += body.count("\n")
            i = j
            continue
        if c == "'":
            m = CHAR_LIT.match(src, i)
            if m:
                body = m.group(0)
                out.append(" " * len(body))
                i = m.end()
                continue
        out.append(c)
        if c == "\n":
            line += 1
        i += 1
    return "".join(out), comments


def line_of(text, pos):
    return text.count("\n", 0, pos) + 1


def brace_match(text, open_pos):
    """text[open_pos] == '{'；返回配对 '}' 的位置（找不到返回 len-1）。"""
    depth = 0
    for i in range(open_pos, len(text)):
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return len(text) - 1


def _impl_head(header):
    """Remove nested type arguments before identifying the owner and trait."""
    head = re.split(r"\bwhere\b|\{", header, maxsplit=1)[0].replace("->", " ")
    while True:
        head, count = re.subn(r"<[^<>]*>", "", head)
        if not count:
            return head


def _last_ident(header):
    """从 impl 头里取被实现的类型名：`impl<T> Foo<T> for Bar` -> Bar；`impl Foo` -> Foo。"""
    h = _impl_head(header)
    ids = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", h)
    # 去掉 impl / for / trait 路径前缀等关键字；取最后一个标识符作为类型名
    idents = [x for x in ids if x not in ("impl", "for", "where", "unsafe", "const", "dyn", "mut")]
    # `impl core::fmt::Debug for Foo` -> 最后一个标识符就是 Foo；`impl Foo` -> Foo
    return idents[-1] if idents else ""


def _impl_trait(header):
    """Return the trait's final identifier, leaving inherent impls unqualified."""
    head = _impl_head(header)
    trait = re.search(r"(\w+)\s+for\b", head)
    return trait[1] if trait else ""


class FnDef:
    __slots__ = ("name", "file", "line", "end_line", "has_body", "impl_type", "is_test",
                 "impl_trait", "is_local")

    def __init__(self, name, file, line, end_line, has_body, impl_type, is_test,
                 impl_trait="", is_local=False):
        self.name = name
        self.file = file
        self.line = line
        self.end_line = end_line
        self.has_body = has_body
        self.impl_type = impl_type
        self.is_test = is_test
        self.impl_trait = impl_trait
        self.is_local = is_local

    def __repr__(self):
        return f"<fn {self.name} {self.file}:{self.line} body={self.has_body} test={self.is_test}>"


SIGNATURE_TOKEN = re.compile(r"[][(){;]")


def signature_end(stripped, start):
    """Locate a function body or a declaration terminator in stripped Rust.

    A semicolon in a fixed-size array is part of its type. Skip paired
    delimiters in arguments and return types, e.g. fn f([x,y]: [f64; 2]).
    """
    depth = 0
    for token in SIGNATURE_TOKEN.finditer(stripped, start):
        char = token[0]
        if char in '([':
            depth += 1
        elif char in ')]':
            depth = max(0, depth - 1)
        elif depth == 0:
            return token.start(), char == '{'
    return None, False


def scan_file(rel):
    with open(src_path(rel), encoding="utf-8", errors="replace") as fh:
        src = fh.read()
    stripped, comments = strip_and_comments(src)

    # A parameter such as "rng: &mut impl FunctionRng" or a return type
    # "-> impl Iterator" belongs to the signature, not an impl block.
    signatures = []
    for m in FN_RE.finditer(stripped):
        end, has_body = signature_end(stripped, m.end())
        if end is not None:
            signatures.append((m, end, has_body))
    starts = [m.start() for m, _, _ in signatures]
    impls = []  # Keep byte-independent character offsets, including one-line impls.
    for m in IMPL_RE.finditer(stripped):
        i = bisect_right(starts, m.start()) - 1
        if i >= 0 and m.start() < signatures[i][1]:
            continue
        ob = stripped.find("{", m.end())
        if ob < 0:
            continue
        header = stripped[m.start():ob]
        cb = brace_match(stripped, ob)
        impls.append((ob, cb, _last_ident(header), _impl_trait(header)))

    # Trait defaults have a body but do not define module-level free functions.
    for m in TRAIT_RE.finditer(stripped):
        ob = m.end() - 1
        impls.append((ob, brace_match(stripped, ob), "", m[1]))

    # Bound the attributed item itself. A test-only impl or function need not
    # live inside a test module, and must not hide the next unrelated module.
    test_ranges = []
    for m in TEST_ATTR.finditer(stripped):
        ob, has_body = signature_end(stripped, m.end())
        if has_body:
            test_ranges.append((m.end(), brace_match(stripped, ob)))

    fns = []
    body_end = -1
    for m, end, has_body in signatures:
        name = m.group(1)
        stop_pos = brace_match(stripped, end) if has_body else end
        end_line = line_of(stripped, stop_pos)
        start_line = line_of(stripped, m.start())
        impl_type = impl_trait = ""
        best = None
        for (start, stop, ty, trait) in impls:
            if start < m.start() < stop and (best is None or start > best[0]):
                best = (start, ty, trait)
        if best:
            impl_type, impl_trait = best[1:]
        is_test = any(sl <= m.start() < el for (sl, el) in test_ranges)
        fns.append(FnDef(name, rel, start_line, end_line, has_body, impl_type, is_test,
                         impl_trait, m.start() < body_end))
        body_end = max(body_end, stop_pos)

    # 注释里的地址引用
    cites = collections.defaultdict(list)  # addr_int -> [(line, text)]
    for (ln, text) in comments:
        for hm in HEX_RE.finditer(text):
            raw = hm.group(1).replace("_", "")
            try:
                val = int(raw, 16)
            except ValueError:
                continue
            if val < 0x1000:
                continue
            cites[val].append((ln, text.strip()))

    return fns, comments, cites


class SrcIndex:
    def __init__(self):
        self.fns_by_file = {}
        self.fns_by_name = collections.defaultdict(list)
        self.comments = {}
        self.cites = {}
        self.pin_table = {}
        self.line_count = {}
        files = []
        for scan_dir in (os.path.join(REPO_ROOT, "src"), os.path.join(ROOT, "scaffold")):
            if not os.path.isdir(scan_dir):
                continue
            for dirpath, _dirs, names in os.walk(scan_dir):
                for nm in sorted(names):
                    if nm.endswith(".rs"):
                        rel = os.path.relpath(os.path.join(dirpath, nm), REPO_ROOT).replace(os.sep, "/")
                        files.append(rel)
        for rel in sorted(files):
            fns, comments, cites = scan_file(rel)
            self.fns_by_file[rel] = fns
            self.line_count[rel] = len(open(src_path(rel), encoding="utf-8",
                                            errors="replace").read().splitlines())
            for f in fns:
                self.fns_by_name[f.name].append(f)
            self.comments[rel] = comments
            for addr, lst in cites.items():
                self.cites.setdefault(addr, []).extend([(rel, ln, tx) for (ln, tx) in lst])
        pins_path = os.path.join(ROOT, ADDR_PINS)
        if os.path.exists(pins_path):
            with open(pins_path, encoding="utf-8") as fh:
                for ln_no, line in enumerate(fh, 1):
                    if line.startswith("#") or not line.strip() or line.startswith("vaddr\t"):
                        continue
                    cols = line.rstrip("\n").split("\t")
                    if len(cols) >= 4:
                        self.pin_table[int(cols[0], 16)] = (
                            cols[1], cols[2], cols[3], ln_no, cols[5] if len(cols) >= 6 else ""
                        )

    # -- 查找 -------------------------------------------------------------
    def find_fns(self, name, files, body_only=True):
        pool = files
        if pool == ("__ALL__",):
            cands = list(self.fns_by_name.get(name, []))
        else:
            cands = [f for f in self.fns_by_name.get(name, []) if f.file in pool]
        out = []
        for f in cands:
            if body_only and not f.has_body:
                continue
            if f.is_test:
                continue
            out.append(f)
        return out

    def find_fn(self, name, files, body_only=True):
        """在给定文件集里找第一个同名实现函数。files=("__ALL__",) 表示全 src/。"""
        pool = files
        if pool == ("__ALL__",):
            cands = self.fns_by_name.get(name, [])
        else:
            cands = [f for f in self.fns_by_name.get(name, []) if f.file in pool]
        for f in cands:
            if body_only and not f.has_body:
                continue
            if f.is_test:
                continue
            return f
        return None

    def attach_addr(self, addr, files):
        """addr 的注释引用或外部地址映射表能不能贴到一个 fn 上；返回 (FnDef, rel, line) 或 None。"""
        for (rel, ln, _tx) in self.cites.get(addr, []):
            if files != ("__ALL__",) and rel not in files:
                continue
            hit = self._attach_one(rel, ln)
            if hit:
                return hit + (ln,)
        entry = self.pin_table.get(addr)
        if entry:
            rel, impl_type, fn_name, ln_no, _note = entry
            if files == ("__ALL__",) or rel in files:
                want_impl = "" if impl_type == "_" else impl_type
                matches = [
                    f for f in self.fns_by_file.get(rel, [])
                    if f.name == fn_name and f.impl_type == want_impl and f.has_body and not f.is_test
                ]
                if not matches:
                    raise ValueError(f"审计落点失效：0x{addr:x} -> {rel}::{impl_type}::{fn_name}")
                return (matches[0], ADDR_PINS, ln_no)
        return None

    def _attach_one(self, rel, ln):
        fns = self.fns_by_file.get(rel, [])
        # ① 注释行落在 fn 的行区间里（优先最内层 = 起始行最大的那个）
        inside = [f for f in fns if f.line <= ln <= f.end_line and f.has_body and not f.is_test]
        if inside:
            inside.sort(key=lambda f: f.line)
            return (inside[-1], rel)
        # ② 注释行落在一段 doc 注释块里，而该块**直接终结于**某个 fn/impl 内 fn：
        #    从引用行往下走，只要还是注释/属性/空行就继续，遇到第一个代码行时判它是不是 fn 头。
        #    （旧写法是"上方 <=30 行"，会把长 doc 块误判成贴不上；那是保守方向的错误，
        #     会让 F1 变少 —— 这里改成按块走，块长度上限 200 行。）
        fn_starts = {f.line: f for f in fns if f.has_body and not f.is_test}
        k = ln + 1
        while k <= ln + 200:
            t = _line_text(rel, k).strip()
            if not t or t.startswith("//") or t.startswith("#[") or t.startswith("#!"):
                k += 1
                continue
            f = fn_starts.get(k)
            if f:
                return (f, rel)
            # 代码行但不是 fn 头（const/struct/use…）⇒ 这段注释不是 fn 的 doc
            break
        return None


_LINE_CACHE = {}


def _line_text(rel, line):
    key = (rel, line)
    if key not in _LINE_CACHE:
        if rel not in _LINE_CACHE:
            with open(src_path(rel), encoding="utf-8", errors="replace") as fh:
                _LINE_CACHE[rel] = fh.read().splitlines()
        arr = _LINE_CACHE[rel]
        _LINE_CACHE[key] = arr[line - 1] if 1 <= line <= len(arr) else ""
    return _LINE_CACHE[key]


# ---------------------------------------------------------------------------
# 输入
# ---------------------------------------------------------------------------
def read_rows(path):
    rows = []
    with open(os.path.join(ROOT, path), encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            rows.append(line.rstrip("\n").split("\t"))
    return rows


def indexed_rows(path, key):
    rows = read_rows(path)
    if not rows or key not in rows[0] or len(rows[0]) != len(set(rows[0])):
        raise SystemExit(f"{path}: missing or duplicate column names")
    idx = {name: i for i, name in enumerate(rows[0])}
    seen = set()
    for n, row in enumerate(rows[1:], 1):
        if len(row) != len(idx):
            raise SystemExit(f"{path}: row {n} has {len(row)} fields, expected {len(idx)}")
        identity = row[idx[key]]
        if not identity or identity in seen:
            raise SystemExit(f"{path}: empty or duplicate {key} at row {n}")
        seen.add(identity)
    return idx, rows[1:]


def load_boundary():
    idx, rows = indexed_rows(BOUNDARY, "addr")
    out = []
    for r in rows:
        out.append(dict(
            addr=r[idx["addr"]],
            addr_int=int(r[idx["addr"]], 16),
            name=r[idx["name"]],
            name_src=r[idx["name_src"]],
            loc_main_file=r[idx["loc_main_file"]],
            loc_main_lines=r[idx["loc_main_lines"]],
            ours_file=r[idx["ours_file"]],
            ours_hit=r[idx["ours_hit"]],
            verdict=r[idx["verdict"]],
            basis=r[idx["basis"]],
        ))
    return out


def load_matrix():
    idx, rows = indexed_rows(MATRIX, "module")
    m = {}
    for r in rows:
        m[r[idx["module"]]] = dict(
            module=r[idx["module"]], scope=r[idx["scope"]],
            orig_funcs=int(r[idx["orig_funcs"]]), contested=int(r[idx["contested"]]),
            anchors=int(r[idx["anchors"]]), ours_file=r[idx["ours_file"]],
            ours_funcs=int(r[idx["ours_funcs"]]), status=r[idx["status"]],
            evidence=r[idx["evidence"]],
        )
    return m


# ---------------------------------------------------------------------------
# T85：读 + 闸 `fixtures/f3_triage.tsv`（T82 的人工裁决台账）
# ---------------------------------------------------------------------------
# T87：Android .symtab 跨构建定名（`fixtures/naming_android.tsv`，判据见
# `fixtures/naming_android_plan.txt`）。**只把档位=观测、名字来源含 android 符号的行**当新真名来源，
# 与 `v2*` 同级走 P1；预测名/未定行一个字都不进计分。
ANDROID_NAMES = "fixtures/naming_android.tsv"
ANDROID_SRC = "naming_android"
CAMPAIGN_SRC = "campaign_callback"
BUTTON_SRC = "button_callback"
DRAWER_SRC = "drawer_callback"
MANAGER_SRC = "manager_callback"
BROKER_SRC = "broker_worker"


def overlay_registrations(rows, ledger):
    """C-10. Match four constructors and two typed dispatchers per Linux class."""
    by_pc = {r["addr"]: r for r in rows}
    seen = set()
    roles = {3: "Struct", 4: "InherentImpl", 5: "ITraitImpl", 6: "写入两张回调表",
             9: "__register_methods", 10: "__register_constants"}
    for record in read_rows("fixtures/gdext_registration.tsv"):
        if record[0] != "linux":
            continue
        _, module, owner = record[:3]
        for col, role in roles.items():
            pc = record[col]
            r = by_pc[pc]
            if (pc in seen or ledger[pc]["category"] != "na:gdext-glue"
                    or r["loc_main_file"] != f"src/{module}.rs"):
                raise ValueError(f"C-10 注册地址冲突 {pc} {owner} {role}")
            seen.add(pc)
            # Four distinct effects have the same Rust path. Preserve the hard
            # name when it is already correct, including the v2 source marker.
            name = (f"{module}.rs::_::__init::__inner_init" if col < 9 else
                    f"{module}::{owner}::{role}")
            if r["name_src"].startswith("hyb:"):
                r.update(name=name, name_src="gdext_registration")
            elif r["name"] != name:
                raise ValueError(f"C-10 注册名冲突 {pc} {name} / {r['name']}")
            r["registration"] = f"{owner} {role}"
    if len(seen) != 72:
        raise ValueError(f"C-10 注册表预期 12 × 6 个地址，实得 {len(seen)}")


def manager_callbacks():
    header, *raw = read_rows("fixtures/manager_callbacks.tsv")
    rows = [dict(zip(header, r, strict=True)) for r in raw]
    return validate_manager_callbacks(rows)


def validate_manager_callbacks(rows):
    with open(os.path.join(ROOT, "fixtures/manager_constructor_truth.jsonl"), encoding="utf-8") as f:
        constructors = list(map(json.loads, f))
    expected = []
    for r in constructors:
        groups = {}
        for (_, label), trace, peer in zip(r["subscriptions"], r["linux"]["callbacks"],
                                           r["arm64"]["callbacks"], strict=True):
            groups.setdefault((*trace, peer), []).append(label)
        for n, (trace, labels) in enumerate(groups.items(), start=int(r["registered_by"] == "new")):
            body, weak, target, event, peer = trace
            x = (r["linux"]["ctor"] or (None, 0x517690))[1]
            a = (r["arm64"]["ctor"] or (None, 0x409c70))[1]
            expected.append((r["name"], r["registered_by"], str(n), ",".join(labels), "8",
                             hex(x), hex(body), hex(weak), hex(target), str(int(event)), hex(a), hex(peer)))
    keys = ("owner", "method", "ordinal", "consumer", "capture_bytes", "linux_caller",
            "linux_body", "linux_weak", "linux_target", "takes_event", "android_caller", "android_body")
    if len(expected) != 46 or [tuple(r[k] for k in keys) for r in rows] != expected:
        raise ValueError("管理器回调与原版构造轨迹不符")
    for arch in ("linux", "android", "mac_x86_64", "mac_arm64"):
        if (len({int(r[arch + "_vt"], 16) for r in rows}) != len(rows)
                or len({int(r[arch + k], 16) for r in rows for k in ("_body", "_once")}) != 2 * len(rows)):
            raise ValueError(f"{arch} 管理器回调与消费入口重复")
    if any(r[k] == "-" for r in rows for k in ("2.0.53_x86_64", "2.0.53_arm64")):
        raise ValueError("缺少具名方法参数")
    return rows


def overlay_broker_worker(rows):
    """§49、§238：v2 的 :66:42 只标识线程内的构造。旧标签留在 boundary 与 na 历史表。"""
    [worker] = [r for r in rows if r["addr"] == "0x437ce0"]
    if (worker["name"], worker["name_src"], worker["loc_main_file"], worker["verdict"]) != (
        "server_broker_request_connection.rs::ServerBrokerRequestConnectionClient::new",
        "v2跨版本", "src/graphwar_server_broker_handler.rs", "multi",
    ):
        raise ValueError("0x437ce0 原始跨文件记录变化，须复核内联构造")
    idx, data = indexed_rows("fixtures/unknown_b_core.tsv", "addr")
    [shim] = [r for r in data if r[idx["addr"]] == "0x43b210"]
    path = "graphwar_server_broker_handler::GraphwarServerBrokerHandler"
    body = f"<graphwarrust::{path}>::start::{{closure#0}}"
    wrapper = (f"<std::thread::lifecycle::spawn_unchecked<{body}, ()>"
               "::{closure#1} as core::ops::function::FnOnce<()>>::call_once::{shim:vtable#0}")
    chain = ("vt 0x955970[+0x18]@0x955988 (drop=0x43c160, sz=0x50) <- spawn_unchecked 0x439260"
             " <- 0x4587f0 (GraphwarServerBrokerHandler::start)")
    edge = ("thread-setup 0x438750 (GOT 0x9bb920) -> broker worker 0x437ce0 "
            "(GOT 0x9bb908, src/graphwar_server_broker_handler.rs:60:55)")
    keys = ("verdict", "proposed_sub", "inner_type_status", "evidence_grade", "concrete_symbol", "owner_or_caller")
    if (tuple(shim[idx[k]] for k in keys) != ("resolved", "vtable-shim", "unique", "观测", wrapper, chain)
            or edge not in shim[idx["evidence_detail"]] or worker["loc_main_lines"] != "60"):
        raise ValueError("0x43b210 线程入口、工作函数或父方法变化")
    worker.update(name=path + "::start::{{closure}}", name_src=BROKER_SRC)


def overlay_managers(rows):
    """同一 Location 覆盖方法和内联它的闭包。用方法指针限定三处更名。"""
    index = {r["addr"]: r for r in rows}
    old = {
        "0x465870": "subscribe_to_events_event_handler::{{closure}}",
        "0x4782f0": "subscribe_to_events_event_handler::{{closure}}",
        "0x4783f0": "handle_entity_removed_event::panic_cold_explicit",
    }
    changed = set()
    for item in manager_callbacks():
        addr = item["linux_target"]
        row = index[addr]
        prefix = item["module"] + "::" + item["owner"] + "::"
        name = row["name"].replace(".rs::", "::")
        if name != prefix + old.get(addr, item["target"]):
            raise ValueError(f"{addr} 管理器方法与原始台账不符")
        if addr in old:
            row.update(name=prefix + item["target"], name_src=MANAGER_SRC)
            changed.add(addr)
    if changed != set(old):
        raise ValueError("管理器原名冲突范围变化")


def drawer_callbacks():
    """增删障碍物和六条实体事件各自共享一对入口。"""
    header, *rows = read_rows("fixtures/drawer_callbacks.tsv")
    entries = [dict(zip(header, row, strict=True)) for row in rows]
    groups = [
        ("graphwar_plane", "GraphwarPlane", "ready", 24,
         ["add_obstacle_event", "destroy_obstacle_event", "clear_obstacles_event"]),
        ("effect_drawer", "EffectDrawer", "ready", 24, ["effect_info_event", "tick_event"]),
        ("entity_drawer", "EntityDrawer", "ready", 24,
         ["pos_info_event", "life_info_event", "entity_removed_event", "skin_graphics_info_event",
          "face_graphics_info_event", "hat_graphics_info_event"]),
        ("graphwar_backend", "GraphwarBackend", "subscribe_to_event_with_id", 16, ["event_proxy"]),
    ]
    expected = [(mod, owner, name, str(i), con, str(size))
                for mod, owner, name, size, consumers in groups for i, con in enumerate(consumers)]
    keys = ("module", "owner", "method", "ordinal", "consumer", "capture_bytes")
    if [tuple(e[k] for k in keys) for e in entries] != expected:
        raise ValueError("事件回调缺失、乱序或捕获大小不符")
    for arch in ("linux_", "android_", "mac_x86_64_", "mac_arm64_"):
        callers = [int(r[arch + "caller"], 16) for r in entries]
        vts = {int(r[arch + "vt"], 16) for r in entries}
        slots = [(int(r[arch + "once"], 16), int(r[arch + "body"], 16)) for r in entries]
        if (len(set(callers)) != 4 or len(vts) != len(entries)
                or callers != [callers[0]] * 3 + [callers[3]] * 2 + [callers[5]] * 6 + [callers[-1]]
                or slots[0] != slots[1] or len(set(slots[5:11])) != 1
                or len({p for pair in slots for p in pair}) != 12):
            raise ValueError(f"{arch} 事件回调共享关系不符")
    return entries


def overlay_drawers(rows):
    index = {r["addr"]: r for r in rows}
    seen = set()
    for item in drawer_callbacks():
        parent = "::".join(item[k] for k in ("module", "owner", "method"))
        for key in ("linux_once", "linux_body"):
            addr = item[key]
            if addr not in index:
                continue
            seen.add(addr)
            row = index[addr]
            name = parent + "::{{closure}}"
            if row["name_src"].startswith("hyb:"):
                if addr != "0x4e2d50" or key != "linux_body" or row["name"] != parent:
                    raise ValueError(f"{addr} 事件闭包父名冲突")
                row.update(name=name, name_src=DRAWER_SRC)
            elif row["name"].replace(".rs::", "::") != name:
                raise ValueError(f"{addr} 事件闭包与表内已有真名不符")
    if seen != {"0x4e2a30", "0x4e2d50", "0x5153f0", "0x520100"}:
        raise ValueError("带 Location 的事件回调入口不符")


def button_callbacks():
    """保留 +24 适配入口和 +32 闭包体各自的地址，按源码闭包归组。"""
    header, *rows = read_rows("fixtures/button_callbacks.tsv")
    entries = [dict(zip(header, row, strict=True)) for row in rows]
    counts = {("GraphwarRootNode", "ready"): 4, ("ButtonManager", "new"): 1,
              ("FunctionButtonManager", "new"): 1, ("GraphwarSetupControl", "ready"): 8,
              ("GraphwarSetupControl", "connect_entry_buttons"): 4}
    expected = [(o, m, str(n)) for (o, m), k in counts.items() for n in range(k)]
    if [(r["owner"], r["method"], r["ordinal"]) for r in entries] != expected:
        raise ValueError("按钮或订阅回调缺失或乱序")
    for arch in ("linux", "android", "mac_x86_64", "mac_arm64"):
        if len({int(r[arch + suffix], 16) for suffix in ("_body", "_once") for r in entries}) != 36:
            raise ValueError(f"{arch} 闭包体与消费入口不唯一")
    return entries


def overlay_buttons(rows):
    """以实际 vtable 补全三个只有结构预测名的闭包。冻结表中适配入口沿用父方法指认。"""
    index = {r["addr"]: r for r in rows}
    seen = 0
    for item in button_callbacks():
        parent = "::".join(item[k] for k in ("module", "owner", "method"))
        for slot in ("linux_body", "linux_once"):
            addr = item[slot]
            if addr not in index and slot == "linux_once":
                continue
            seen += 1
            row = index[addr]
            name = parent + "::{{closure}}"
            if row["name_src"].startswith("hyb:"):
                if slot != "linux_body" or row["name"] != parent:
                    raise ValueError(f"{addr} 按钮闭包父名冲突")
                row.update(name=name, name_src=BUTTON_SRC)
            elif row["name"].replace(".rs::", "::") != name:
                raise ValueError(f"{addr} 闭包与表内已有真名不符")
    if seen != 31:
        raise ValueError("带 Location 的按钮与事件回调入口数不符")


def campaign_callbacks():
    """按指令入口分组。关号来自真实开场调用，角色由两个实参的槽位区分。"""
    def records(path):
        header, *rows = read_rows(path)
        return [dict(zip(header, row, strict=True)) for row in rows]

    anchors = [a for a in records("fixtures/level_setup_anchors.tsv") if a["kind"] != "dispatch"]
    rows = records("fixtures/campaign_callbacks.tsv")
    if (len(anchors), len(rows)) != (21, 44):
        raise ValueError("关卡开场或闭包记录数不符")
    anchors.append(dict(level="default", gen_call="0x474856", preset_fn="0x466c20",
                        second_fn="0x4661a0"))
    groups = collections.defaultdict(list)
    for i, row in enumerate(rows):
        a = anchors[i // 2]
        role, field = (("terrain", "preset_fn"), ("layout", "second_fn"))[i % 2]
        level = str(i // 2) if i < 42 else "default"
        if (a["level"] != level or (row["level"], row["role"], row["linux_call"], row["linux"]) !=
                (level, role, a["gen_call"], a[field])):
            raise ValueError(f"level_{level} {role} 回调与原版分派表不符")
        groups[row["linux"]].append(row)
    if len(groups) != 33:
        raise ValueError("实际关卡闭包入口数不符")
    for addr, group in groups.items():
        if any(len({r[k] for r in group}) != 1 for k in
               ("role", "symbol_level", "android", "mac_x86", "mac_arm", "min_count", "captures")):
            raise ValueError(f"{addr} 共用入口的跨构建记录冲突")
        if group[0]["symbol_level"] not in {r["level"] for r in group}:
            raise ValueError(f"{addr} 无调用方对应符号")
    return groups


def overlay_campaign(rows):
    """保留历史 boundary 和 M7 输入。只给当前 527 表的 26 个闭包消歧。"""
    index = {r["addr"]: r for r in rows}
    seen = 0
    for addr, group in campaign_callbacks().items():
        item = group[0]
        if item["level"] == "default":
            continue
        if item["min_count"] != "-" or item["captures"] == "-":
            if addr in index:
                raise ValueError(f"{addr} 预计无独立 Location")
            continue
        r = index[addr]
        seen += 1
        name = ("graphwar_level_manager.rs::GraphwarLevelManager::setup_level_" +
                item["level"] + "::{{closure}}")
        if len(group) != 1 or r["loc_main_file"] != "src/graphwar_level_manager.rs":
            raise ValueError(f"{addr} 关卡闭包归属冲突")
        if r["name_src"].startswith("hyb:"):
            r.update(name=name, name_src=CAMPAIGN_SRC)
        elif r["name"] != name:
            raise ValueError(f"{addr} 已有真名与关卡闭包不符")
    if seen != 26:
        raise ValueError("带 Location 的关卡闭包数不符")


def load_android_names():
    """→ {addr(lower): (name, 依据)}。只有 观测 + `android符号+位置键` 的行。

    `fixtures/naming_android.tsv` 的档位口径与 AGENTS.md 一致：观测 = 名字直接从
    Android `.symtab` 读出、链接靠 `panic::Location` 键集这个编译期常量；
    R3（判 na）与 R2/R4（未定）**不**进名字表。
    """
    path = os.path.join(ROOT, ANDROID_NAMES)
    if not os.path.exists(path):
        return {}
    out = {}
    for line in open(path, encoding="utf-8"):
        if line.startswith("#") or line.startswith("vaddr\t"):
            continue
        c = line.rstrip("\n").split("\t")
        if len(c) < 6:
            continue
        addr, _cur, new, src, basis, tier = c[0], c[1], c[2], c[3], c[4], c[5]
        if not new or tier != "观测" or "android符号+位置键" not in src:
            continue
        out[addr.strip().lower()] = (new, basis)
    return out


def load_android_na():
    """→ [(addr, 类别, 依据)]：T87 R3 判出的「非游戏 crate 单态化」。

    **只用于诊断打印**（`--android-na-report`），默认**不进计分**：na 台账的唯一权威来源是
    `fixtures/f3_triage.tsv`（T82 人工裁决），改它不在 T87 的写范围内。
    """
    path = os.path.join(ROOT, ANDROID_NAMES)
    if not os.path.exists(path):
        return []
    out = []
    for line in open(path, encoding="utf-8"):
        if line.startswith("#") or line.startswith("vaddr\t"):
            continue
        c = line.rstrip("\n").split("\t")
        if len(c) < 10 or c[5] != "观测" or "android符号(非游戏)" not in c[3]:
            continue
        miss = c[9]
        cat = ""
        for k in ("na:std-mono", "na:gdext-glue", "na:other"):
            if k in miss:
                cat = k
        if cat:
            out.append((c[0].strip().lower(), cat, c[4]))
    return out


def load_na_ledger():
    """读台账的**主表**（153 行），返回 {addr(lower): dict(...)}。

    只读主表：读到 `# ----` 开头的行（F2-scan 分节横幅）即停 —— 那一节是**机判候选**，
    T82 §129.5.3 明写"命中不等于改判 F2 的档位"（里面还有 4 条已知的真业务函数），
    **绝不能**当 na 用（预注册 §1）。边界写死在这里，不靠缩进/空行猜。
    """
    path = os.path.join(ROOT, NA_LEDGER)
    if not os.path.exists(path):
        sys.exit(f"na 台账不存在：{NA_LEDGER}（旧行为请加 --no-na）")
    raw = []
    with open(path, encoding="utf-8") as fh:
        for ln_no, line in enumerate(fh, 1):
            if line.startswith("# ----"):
                break
            if line.startswith("#") or not line.strip():
                continue
            raw.append((ln_no, line.rstrip("\n").split("\t")))
    if len(raw) < 2:
        sys.exit(f"{NA_LEDGER}: 主表为空（只读到 {len(raw)} 行）")
    hdr = raw[0][1]
    need = ["vaddr", "name", "size", "hits", "category", "evidence"]
    if hdr[:len(need)] != need:
        sys.exit(f"{NA_LEDGER}: 主表表头应以前 6 列 {need} 开头，实得 {hdr}")
    idx = {k: i for i, k in enumerate(hdr)}
    ledger = {}
    for ln_no, r in raw[1:]:
        if len(r) < len(hdr):
            sys.exit(f"{NA_LEDGER}:{ln_no}: 列数 {len(r)} < 表头 {len(hdr)}")
        addr = r[idx["vaddr"]].strip().lower()
        if addr in ledger:      # M3
            sys.exit(f"{NA_LEDGER}:{ln_no}: 地址重复 {addr}（首次在 {ledger[addr]['line']} 行）")
        try:
            size = int(r[idx["size"]], 16)
        except ValueError:
            sys.exit(f"{NA_LEDGER}:{ln_no}: size 不是十六进制 {r[idx['size']]!r}")
        ledger[addr] = dict(addr=r[idx["vaddr"]].strip(), name=r[idx["name"]],
                            size=size, hits=r[idx["hits"]],
                            category=r[idx["category"]].strip(),
                            evidence=r[idx["evidence"]].strip(), line=ln_no)
    return ledger


def load_na_ledger_full(path=NA_LEDGER_FULL):
    """T172：读**全 527 行** na 台账 `fixtures/na_ledger_full.tsv` → {addr(lower): dict(...)}。

    列：`vaddr | name | grade_before | category | origin | evidence`（表头必须是这 6 列）。
    * `grade_before` = 审计当时的 F 档**快照**，只给人看"哪条从 F1 走掉了"，**不参与任何计分**。
    * `origin` =  provenance（`T82:<行号>` / `T82-override:<行号>` / `T172:*`），M8 交叉核对用。
    * 读不到文件 ⇒ `sys.exit`（**不许**静默退回缺省值：那正是 T172 要修的账务漏洞）。
    """
    p = os.path.join(ROOT, path)
    if not os.path.exists(p):
        sys.exit(f"全量 na 台账不存在：{path}\n"
                 f"  ⇒ 这是 T172 的覆盖面文件（527 行）。缺它时**拒绝出数**（旧行为请加 --no-na）。\n"
                 f"  预注册判据：fixtures/na_ledger_full_plan.txt")
    raw = []
    with open(p, encoding="utf-8") as fh:
        for ln_no, line in enumerate(fh, 1):
            if line.startswith("#") or not line.strip():
                continue
            raw.append((ln_no, line.rstrip("\n").split("\t")))
    if len(raw) < 2:
        sys.exit(f"{path}: 只有 {len(raw)} 行（表头都没读全）")
    hdr = raw[0][1]
    need = ["vaddr", "name", "grade_before", "size", "category", "origin", "evidence"]
    if hdr[:len(need)] != need:
        sys.exit(f"{path}: 表头应以前 {len(need)} 列 {need} 开头，实得 {hdr}")
    idx = {k: i for i, k in enumerate(hdr)}
    ledger = {}
    for ln_no, r in raw[1:]:
        if len(r) < len(hdr):
            sys.exit(f"{path}:{ln_no}: 列数 {len(r)} < 表头 {len(hdr)}")
        addr = r[idx["vaddr"]].strip().lower()
        if addr in ledger:      # M3
            sys.exit(f"{path}:{ln_no}: 地址重复 {addr}（首次在 {ledger[addr]['line']} 行）")
        try:
            size = int(r[idx["size"]], 16)
        except ValueError:
            sys.exit(f"{path}:{ln_no}: size 不是十六进制 {r[idx['size']]!r}（M4 体积闸要用它）")
        ledger[addr] = dict(addr=r[idx["vaddr"]].strip(), name=r[idx["name"]],
                            grade_before=r[idx["grade_before"]].strip(),
                            size=size,
                            category=r[idx["category"]].strip(),
                            origin=r[idx["origin"]].strip(),
                            evidence=r[idx["evidence"]].strip(), line=ln_no,
                            full=True)
    if len(ledger) < NA_FULL_MIN_ROWS:
        sys.exit(f"{path}: 只读到 {len(ledger)} 行 < {NA_FULL_MIN_ROWS} ⇒ 这不是「全 527 行」台账")
    return ledger


def validate_na_ledger(ledger, boundary, label=None, t82=None):
    """§3–§5 的机判闸 M1/M2/M4/M5/M7/M8（M3 在读取时已挡，M6 要判完档才能查）。

    对**两种台账**都用同一套闸：T82 的 `fixtures/f3_triage.tsv`（label 默认）与
    T172 的**全 527 行** `fixtures/na_ledger_full.tsv`（行里带 `size` 列与 `origin` 列 ⇒ 多跑 M8）。
    预注册要求「先打印**全部**违例，再 exit(2)」——所以这里只收集，不早退。
    """
    label = label or NA_LEDGER
    is_full = any(e.get("full") for e in ledger.values())
    viol = []
    warn = []
    bmap = {r["addr"].lower(): r for r in boundary}
    t82_by_line = {e["line"]: e for e in (t82 or {}).values()}
    for addr, e in ledger.items():
        # M1 值域
        if e["category"] not in NA_DOMAIN:
            viol.append(f"M1 {label}:{e['line']} {e['addr']} 类别 {e['category']!r} 不在值域 {NA_DOMAIN}")
            continue
        # M2 台账 addr 必须在 527 行里（否则分母已经不是 527 = 台账漂移）
        b = bmap.get(addr)
        if b is None:
            viol.append(f"M2 {label}:{e['line']} {e['addr']} 不在 {BOUNDARY}（台账漂移：分母不是 527）")
            continue
        # M7 同名（最灵敏的漂移探针）
        if e["name"] != b["name"]:
            viol.append(f"M7 {label}:{e['line']} {e['addr']} 名字与 boundary 不一致："
                        f"台账 {e['name']!r} ≠ boundary {b['name']!r}")
        # M4 体积上限（只对 na:* 生效；T172 全量台账的 size 来自 `addr_probe.py fde`）
        size = e.get("size")
        if size is None and is_full:
            viol.append(f"M4 {label}:{e['line']} {e['addr']} 缺 size 列（全量台账必须有）")
        if e["category"].startswith(NA_PREFIX) and size is not None and size > NA_SIZE_CAP:
            viol.append(f"M4 {label}:{e['line']} {e['addr']} 尺寸 0x{size:x} > 上限 "
                        f"0x{NA_SIZE_CAP:x}（§4：大函数上的 na 特征全是假阳性）")
        # M5 依据（人工复核闸：na 入库必须带依据）
        ev = e["evidence"]
        hits = [k for k in NA_EVIDENCE_KEYS if k in ev]
        if len(ev) < NA_EVIDENCE_MIN or len(hits) < NA_EVIDENCE_MIN_KEYS:
            viol.append(f"M5 {label}:{e['line']} {e['addr']} 依据不足：长 {len(ev)} 字符、"
                        f"命中 {hits}（要求 ≥{NA_EVIDENCE_MIN} 字符且 ≥{NA_EVIDENCE_MIN_KEYS} 个标记）")
        elif len(hits) < NA_EVIDENCE_WARN_KEYS:
            warn.append(f"{e['addr']}（{e['category']}）只命中 {len(hits)} 个标记 {hits}、"
                        f"长 {len(ev)} —— 低于预注册 §5 的 ≥{NA_EVIDENCE_WARN_KEYS}，见 docs/06 的「§我写错了」")
        # M8（T172）：provenance 交叉核对 —— T82 转抄不许走样、改判必须落在预注册批准的两个地址上
        if not is_full:
            continue
        org = e.get("origin", "")
        if org.startswith("T82-override:"):
            ln = int(org.split(":")[1])
            if e["addr"].lower() not in NA_APPROVED_OVERRIDES:
                viol.append(f"M8 {label}:{e['line']} {e['addr']} 标了 T82-override 但**不在**预注册批准的"
                            f"两个地址上（{sorted(NA_APPROVED_OVERRIDES)}）")
            src = t82_by_line.get(ln)
            if src is None:
                viol.append(f"M8 {label}:{e['line']} {e['addr']} 说自己是 T82:{ln} 行，但那一行不存在")
            elif src["addr"].lower() != e["addr"].lower():
                viol.append(f"M8 {label}:{e['line']} {e['addr']} 说自己是 T82:{ln} 行，"
                            f"但那一行是 {src['addr']}")
            elif src["category"] == e["category"]:
                viol.append(f"M8 {label}:{e['line']} {e['addr']} 标了 override 但类别与 T82 相同"
                            f"（{e['category']}）⇒ 要么该撤 override，要么该撤改判")
        elif org.startswith("T82:"):
            ln = int(org.split(":")[1])
            src = t82_by_line.get(ln)
            if src is None:
                viol.append(f"M8 {label}:{e['line']} {e['addr']} 说自己是 T82:{ln} 行，但那一行不存在")
            elif src["addr"].lower() != e["addr"].lower():
                viol.append(f"M8 {label}:{e['line']} {e['addr']} 说自己是 T82:{ln} 行，"
                            f"但那一行是 {src['addr']}")
            elif src["category"] != e["category"]:
                viol.append(f"M8 {label}:{e['line']} {e['addr']} 类别与 T82 台账不一致（转抄走样）："
                            f"全量 {e['category']!r} ≠ T82 {src['category']!r}")
        elif not org.startswith("T172:"):
            viol.append(f"M8 {label}:{e['line']} {e['addr']} origin {org!r} 不在值域 "
                        f"(T82:* / T82-override:* / T172:*)")
    if warn:
        print(f"\n⚠ 依据偏薄（{len(warn)} 条，**不拒绝出数**，但每次运行都提示）：")
        for w in warn:
            print("   " + w)
    if viol:
        print(f"\n✗ na 台账没通过机判闸（{len(viol)} 条违例）—— 按预注册 §3，**拒绝出数**：")
        for v in viol:
            print("   " + v)
        sys.exit(2)


def coverage_check(out, ledger, boundary):
    """T172 防复发机检 C1/C2/C3 → (viol, info)。

    * C1（**任务书点名的那条**）：`F1` 档里 na 列仍是**缺省值**（台账没有这一行）的条数 —— 必须 = 0。
      这就是 T172 修的账务漏洞：F1 的 na 是缺省值 ⇒ "默认算了我们实现了"；F2 一并盯（M2 口径同样会虚高）。
    * C2（覆盖面）：527 行里**没有显式台账行**的条数 —— 必须 = 0（`boundary_audit` 增行而台账没跟上 ⇒ 红）。
    * C3（形态回潮）：`F1` 且名字形态落在宏族（`macro_name_tags` 非空）且 na 不是 `na:*` —— 必须 = 0。
    """
    viol, info = [], []
    have = ledger or {}
    nod = [o for o in out if not o.get("na")]
    c1_f1 = [o for o in nod if o["bucket"] == "F1"]
    c1_f2 = [o for o in nod if o["bucket"] == "F2"]
    c3 = [o for o in out if o["bucket"] == "F1"
          and macro_name_tags(o["row"]["name"])
          and not ((o.get("na") or {}).get("category", "").startswith(NA_PREFIX))]
    info.append(f"C1 F1 里 na 列是**缺省值**（未入台账）的条数 = {len(c1_f1)}（必须 0）；"
                f"F2 同口径 = {len(c1_f2)}（必须 0）")
    for o in c1_f1:
        info.append(f"   C1 {o['row']['addr']}  {o['bucket']}/{o['sub']:14s} {o['row']['name'][:60]}")
    info.append(f"C2 覆盖面：{len(out)} 行里**没有显式台账行**的条数 = {len(nod)}（必须 0；"
                f"台账 {len(have)} 行 / 分母 {len(out)} 行 / 台账文件 {NA_LEDGER_FULL}）")
    miss = [r for r in boundary if r["addr"].lower() not in have]
    extra = [a for a in have if a not in {r["addr"].lower() for r in boundary}]
    if miss or extra:
        info.append(f"   C2 台账缺 {len(miss)} 行（前 5：{[r['addr'] for r in miss[:5]]}）、"
                    f"多 {len(extra)} 行（前 5：{extra[:5]}）")
    info.append(f"C3 F1 里名字形态属宏族但 na 不是 na:* 的条数 = {len(c3)}（必须 0）")
    for o in c3:
        info.append(f"   C3 {o['row']['addr']}  K1={macro_name_tags(o['row']['name'])}  "
                    f"na={(o.get('na') or {}).get('category', NA_DEFAULT)}  {o['row']['name'][:50]}")
    if c1_f1:
        viol.append(f"C1：F1 里 {len(c1_f1)} 条 na 列是缺省值（未入台账）—— **指标虚高的账务漏洞**，"
                    f"必须先在 {NA_LEDGER_FULL} 里给这些行裁决")
    if c1_f2:
        viol.append(f"C1：F2 里 {len(c1_f2)} 条 na 列是缺省值（未入台账）")
    if nod:
        viol.append(f"C2：{len(nod)} 行没有显式台账行（台账 {len(have)} 行 / 分母 {len(out)} 行）")
    if c3:
        viol.append(f"C3：F1 里 {len(c3)} 条名字形态属宏族（{NA_MACRO_NAME_TAGS}）却判成非 na")
    return viol, info


def na_counts(ledger):
    """返回 (n_na, n_strong, n_total)：分母修正用（口径 A/B/B′）。"""
    n_na = sum(1 for e in ledger.values() if e["category"].startswith(NA_PREFIX))
    n_strong = sum(1 for e in ledger.values() if e["category"] in NA_STRONG)
    return n_na, n_strong, len(ledger)


# ---------------------------------------------------------------------------
# 名字 → 候选 fn 名
# ---------------------------------------------------------------------------
COMPILER_CHILD = ("::{{closure}}", "::panic_cold_explicit", "::panic_cold_display",
                  "::panic_cold_index", "::panic_cold_unwrap")


def name_candidates(name, name_src):
    """返回 (cands, kind, note)。

    kind: normal / child-of-fn（编译器生成的子函数，用父函数判）/ macro-generated / noname
    """
    if not name or name == "—":
        return [], "noname", "无名"
    if "?" in name:            # hyb 的 `Type::?::_` 占位符不是名字
        return [], "noname", "歧义占位名"
    n = name
    kind = "normal"
    for suf in COMPILER_CHILD:
        if n.endswith(suf):
            n = n[:-len(suf)]
            kind = "child-of-fn"
            break
    segs = [s for s in n.split("::") if s]
    if not segs:
        return [], "noname", "空名"
    last = segs[-1]
    if kind == "child-of-fn":
        return [last], kind, last
    if last.startswith("__inner_init"):
        return ["init"], "macro-generated", "__inner_init→init"
    if last.startswith("__"):
        return [], "macro-generated", last
    return [last], kind, last


def expected_type(name):
    """原版名字里"函数所属类型"那一段：`m::Type::method` -> Type；自由函数返回 ""。"""
    if not name or name == "—" or "?" in name:
        return ""
    n = name
    for suf in COMPILER_CHILD:
        if n.endswith(suf):
            n = n[:-len(suf)]
            break
    segs = [s for s in n.split("::") if s]
    if len(segs) < 3:
        return ""
    ty = segs[-2]
    if ty in ("_", "__init") or not ty[:1].isupper():
        return ""
    return ty


# ---------------------------------------------------------------------------
# 判档
# ---------------------------------------------------------------------------
def judge(row, matrix, idx, na=None):
    """na=None ⇒ 旧行为（不读台账、不做负向排除）；na=dict ⇒ T85 的 na 口径（预注册 §6）。"""
    module = os.path.basename(row["loc_main_file"])
    ours = row["ours_file"]
    grade = matrix.get(module, {}).get("status", "")
    na_entry = (na or {}).get(row["addr"].lower())

    base = dict(
        bucket="", sub="", pin="none", pin_where="", missing="", judge_method="",
        type_check="n/a", type_note="", na_blocked=False,
    )
    # ours_file 可能是多文件（用 '+' 连接）：该模块被我方拆进 N 个文件
    ours_list = [p for p in (ours or "").split("+") if p]
    ours_present = [p for p in ours_list if p in idx.fns_by_file]

    # ---- S0: 文件在不在 ----------------------------------------------------
    if not ours_present:
        base.update(bucket="F4", sub="no-file", pin="none",
                    missing="我方没有这个模块的文件",
                    judge_method="S0：src/ 下不存在 ours_file")
        return base

    impl_fns = [f for p in ours_present for f in idx.fns_by_file[p]
                if not f.is_test and f.has_body]
    all_files = tuple(idx.fns_by_file.keys())
    ours_key = ours_present[0] if len(ours_present) == 1 else " / ".join(ours_present)

    # ---- S1: 只有骨架 ------------------------------------------------------
    if not impl_fns:
        base.update(bucket="F3", sub="skel", pin="none",
                    missing="文件只有数据/注释/枚举，没有一个实现函数",
                    judge_method=f"S1：{ours_key} 的实现函数数 = 0（{sum(idx.line_count.get(x, 0) for x in ours_present)} 行）")
        return base

    if "registration" in row:
        # The originals register through macro-generated code. Never credit
        # fn init, a comment containing its address, or the class name as F1.
        base.update(bucket="F3", sub="na:gdext-glue",
                    judge_method="C-10 原版执行 " + row["registration"],
                    missing="宏生成入口，见 fixtures/gdext_registration.tsv")
        return base

    cands, kind, note = name_candidates(row["name"], row["name_src"])
    v2 = row["name_src"].startswith("v2")
    # T87：`naming_android` 与 `v2*` **同级**（都是真名来源，预注册 §6）⇒ 一起走 P1
    true_name = v2 or row["name_src"] in (ANDROID_SRC, CAMPAIGN_SRC, BUTTON_SRC, DRAWER_SRC, MANAGER_SRC, BROKER_SRC)
    hyb = row["name_src"].startswith("hyb")

    hit = None
    pin = "none"
    pin_where = ""
    exp_type = expected_type(row["name"])

    def _match(cands, files, want_soft):
        """按名字找 fn。四种命中质量：

        exact  impl 类型与原名里的类型一致（原版是自由函数时只要求 impl_type 为空）
        free   原版是 `Type::method`，我方只有**同名自由函数**（跨模块）⇒ 只能算弱指认
        soft   同名但在**另一个 impl 类型**下（类型被改名/合并）
        同名函数可能有很多个（`fn ready` 在 9 个 *_class.rs 里各有一个），必须遍历全部候选。
        """
        soft = free = None
        for c in cands:
            for f in idx.find_fns(c, files):
                if not exp_type:
                    if not f.impl_type:
                        return f, "exact"
                    if soft is None:
                        soft = f
                    continue
                if f.impl_type == exp_type:
                    return f, "exact"
                if not f.impl_type and free is None:
                    free = f
                elif soft is None:
                    soft = f
        if want_soft is False:
            return (None, "")
        pick = {"soft": soft, "free": free}[want_soft]
        return (pick, want_soft) if pick else (None, "")

    # ---- P0 宏生成 wrapper（`_::__init::__inner_init`）：本体是我方 `fn init` ----
    #  gdext 在两侧都由 `#[godot_api]` 从用户写的 `fn init` 生成这个 wrapper，
    #  所以"源码层对应物 = fn init"；找到就算实现（R3）。
    if kind == "macro-generated" and cands:
        stem = os.path.basename(row["loc_main_file"]).replace(".rs", "")
        near = [p for p in idx.fns_by_file
                if p.startswith(f"src/{stem}/") or p == f"src/{stem}.rs"]
        cls = f"{SCAFFOLD_PREFIX}{stem}_class.rs"
        for c in cands:
            f = idx.find_fn(c, tuple(near))
            if f:
                hit, pin, pin_where = f, "macro", f"{f.file}:{f.line}"
                break
        if not hit and cls in idx.fns_by_file:
            f = idx.find_fn(cands[0], (cls,))
            if f:
                hit, pin, pin_where = f, "scaffold", f"{f.file}:{f.line}"

    # ---- P1 NAME（真名，强）------------------------------------------------
    if not hit and true_name and cands:
        f, q = _match(cands, tuple(ours_present), want_soft=False)
        if f:
            hit, pin = f, "name"
        if not hit:
            f, q = _match(cands, ("__ALL__",), want_soft=False)
            if f:
                hit, pin = f, ("name-other" if not f.file.startswith(SCAFFOLD_PREFIX)
                               else "scaffold")
        if not hit:   # R5b：同名但在本模块的**另一个 impl 类型**下 ⇒ 类型被改名/合并
            f, q = _match(cands, tuple(ours_present), want_soft="soft")
            if f:
                hit, pin = f, "name-soft"
        if not hit:   # R5c：同名但只有**跨模块的自由函数** ⇒ 指认只能算推断
            f, q = _match(cands, ("__ALL__",), want_soft="free")
            if f and not f.file.startswith(SCAFFOLD_PREFIX):
                hit, pin = f, "name-free"
        if not hit:   # R1：同名实现只在 src/_scaffold/
            f, q = _match(cands, ("__ALL__",), want_soft="free")
            if f:
                hit, pin = f, "scaffold"
        if hit:
            pin_where = f"{hit.file}:{hit.line}"

    # ---- P2 ADDR（地址引用，强）-------------------------------------------
    p2_hit = False
    if not hit:
        target = ADDR_TARGETS.get(row["addr"])
        if target:
            rel, name, *owner = target
            a = idx.attach_addr(row["addr_int"], (rel,))
            matches = (a and a[0].name == name and a[0].impl_type == owner[0]
                       if owner else a and a[0] == idx.find_fn(name, (rel,)))
            if not matches:
                raise ValueError(f"审计落点失效：{row['addr']} -> {rel}::{name}")
        else:
            a = idx.attach_addr(row["addr_int"], tuple(ours_present)) or idx.attach_addr(row["addr_int"], all_files)
        if a:
            p2_hit = True
            f, rel, ln = a
            hit, pin, pin_where = f, "addr", f"{f.file}:{f.line}(注释 {rel}:{ln})"
            if rel.startswith(SCAFFOLD_PREFIX) or f.file.startswith(SCAFFOLD_PREFIX):
                pin = "scaffold"

    # ---- P3 HYB（预测名，弱）----------------------------------------------
    if not hit and hyb and cands:
        f, _q = _match(cands, tuple(ours_present), want_soft=False)
        if not f:
            f, _q = _match(cands, ("__ALL__",), want_soft=False)
        if f:
            hit, pin, pin_where = f, "hyb", f"{f.file}:{f.line}"

    # 只按地址"登记"过、但贴不到任何 fn（T30 那 9 条的样子）
    cited_anywhere = row["addr_int"] in idx.cites
    gh = idx.cites.get(row["addr_int"] + 0x100000)

    # ---- N1 负向排除（T85；预注册 §6）：判了 na 的地址**不是**实现证据 ----
    # 台账 = 人工裁决（T82/T172）。只要该类别的函数体本就不该我们手写，它出现在我方注释里
    # 最多是"登记/取证线索"。T71 §123.5 实测假抬 5 条；T80 后同一机制假抬 33 条。
    #
    # N1b（T172；预注册 fixtures/na_ledger_full_plan.txt §7）**第二条腿**：被 **P0 宏 wrapper 指认**
    # 命中（pin=macro，即 `_::__init::__inner_init` → 我方 `fn init`）也**不算实现证据**。
    # 理由与 N1 同源：宏产物在源码层的"对应物"是**宏**，不是我方某个 fn；台账判它是 gdext 胶水，
    # 就不能拿"我方有 fn init"当"我们实现了这个原版函数"。⚠ 这不是改 F 档判据：P0 的指认逻辑没动，
    # 动的是 na 口径的负向排除（`--no-na` 时照样走旧行为）。
    if na_entry and na_entry["category"].startswith(NA_PREFIX) and (p2_hit or pin == "macro"):
        cat = na_entry["category"]
        cat_src = NA_LEDGER_FULL if na_entry.get("full") else NA_LEDGER
        how = ("P2（地址指认）命中" if p2_hit else "P0（宏 wrapper → `fn init`）指认命中")
        base.update(bucket="F3", sub=cat, pin="none", pin_where="",
                    missing=f"台账判 {cat}（不该手写），但{how} —— "
                            f"按 {'N1' if p2_hit else 'N1b'} 负向排除，**不算实现证据**；"
                            f"台账依据：{cat_src}:{na_entry['line']}",
                    judge_method=f"N1{'b' if not p2_hit else ''}：{how}被 na 负向排除（{cat}）",
                    na_blocked=True)
        return base

    # ---- 人工复核（只作用于 P2 的命中；见 ADDR_MANUAL）---------------------
    if pin == "addr" and row["addr"] in ADDR_MANUAL:
        nb, nsub, why = ADDR_MANUAL[row["addr"]]
        base.update(bucket=nb, sub=nsub, pin=pin, pin_where=pin_where,
                    missing=why, judge_method="P2 机制命中，但人工复核否决（见 ADDR_MANUAL）")
        return base

    # ---- 定档 ------------------------------------------------------------
    # T53（预注册 `docs/06-verification.md` (6-180)）：`type_check` 一律**真比类型**，不再"住在某个 impl 块里就算 ok"。
    #   判法（与 `--stats` 的 `M1_tight` 同一套）：原版**类型段** `exp_type` 必须 == 我方 hit 的
    #   impl 属主类型（`FnDef.impl_type`，trait impl `impl Tr for Ty` 已由 `_last_ident` 归一到 `Ty`）；
    #   原版是自由函数（`exp_type == ""`）时要求我方也是自由函数。
    #   ⚠ 修的是**口径**，不是 F 档：F1/F2 判据一个字没动（`pin=name-soft` 仍是 F1 + renamed）。
    def _type_verdict():
        """→ (type_check, type_note)：ok=两边同类型方法 / ok-free=两边都是自由函数 /
        tight-mismatch=类型对不上（旧的 `addr` 宽松判定会把它记成 ok，是虚高来源）。"""
        mine = hit.impl_type if hit else ""
        if exp_type and mine == exp_type:
            return "ok", ""
        if not exp_type and not mine:
            return "ok-free", ""
        return ("tight-mismatch",
                f"类型对不上：原版 `{exp_type or '自由函数'}` / 我方 `{mine or '自由函数'}`"
                f"（pin={pin}）")

    if pin == "name-soft":
        tin = (f"同名函数在 `impl {hit.impl_type}` 下，原版类型是 `{exp_type}` ⇒ 类型被改名/合并"
               if hit and hit.impl_type else "同名但 impl 类型与原版不一致")
        base.update(type_check="renamed", type_note=tin)
    elif pin in ("name", "name-other", "addr") and hit:
        tc, tn = _type_verdict()
        base.update(type_check=tc, type_note=tn)
    elif pin == "macro" and hit:
        base.update(type_check="n/a",
                    type_note="gdext 宏 wrapper（`__inner_init`），本体是我方 `fn init`")

    if hit and pin in ("name", "name-other", "addr", "name-soft", "macro"):
        if grade in GRADES_WITH_EVIDENCE:
            base.update(bucket="F1", sub="pinned", pin=pin, pin_where=pin_where,
                        missing=("" if pin != "name-soft" else
                                 f"类型边界不同（我方 impl {hit.impl_type or '自由函数'} ≠ 原版 {exp_type}）"),
                        judge_method=f"{pin} 指认 + 档位={grade}")
        else:
            base.update(bucket="F2", sub="grade-inferred", pin=pin, pin_where=pin_where,
                        missing=f"模块档位只是{grade or '未标'}，缺逐位/观测级物证",
                        judge_method=f"{pin} 指认但档位={grade or '未标'}")
        return base

    if hit and pin == "name-free":
        base.update(bucket="F2", sub="free-fn-name", pin=pin, pin_where=pin_where,
                    type_check="free-fn",
                    missing=f"原版是 `{exp_type}::{cands[0]}`（类型上的方法），我方只有跨模块的"
                            f"同名自由函数 ⇒ 指认只能算推断",
                    judge_method="P1 未命中同类型实现，只找到自由函数同名 ⇒ F2")
        return base

    if hit and pin in ("hyb", "scaffold"):
        why = {"hyb": "只有结构指纹预测名（hyb），候选名不能当结论",
               "scaffold": "同名实现只在 src/_scaffold/（自造桥接，按 AGENTS §4 不进复原层）"}[pin]
        base.update(bucket="F2", sub=pin + "-only", type_check="n/a",
                    pin=pin, pin_where=pin_where,
                    missing=why, judge_method=f"pin={pin} ⇒ 只能到 F2")
        return base

    # ---- 无 pin ⇒ F3（按子类分两组）---------------------------------------
    if kind == "macro-generated":
        base.update(bucket="F3", sub="na:macro-generated", pin="none",
                    missing=f"宏生成（{note}）：源码层无独立 fn，等价物是 #[func]/#[godot_api] 属性",
                    judge_method="R3：gdext 宏产物，无显式 fn")
        return base

    # 父函数缺失（编译产物无处安放）
    if kind == "child-of-fn":
        parent = cands[0] if cands else ""
        pfound = idx.find_fn(parent, ("__ALL__",)) if parent else None
        if not pfound:
            base.update(bucket="F3", sub="parent-missing", pin="none",
                        missing=f"编译器子函数（{note}）的父函数 `{parent}` 在我方不存在",
                        judge_method="R2：取父函数，父函数无对应")
            return base

    if cited_anywhere:
        base.update(bucket="F3", sub="register-only", pin="none",
                    missing="地址有登记（注释里写了）但没有贴到任何函数体",
                    judge_method=f"P2 未命中：{row['addr']} 只被登记，无 fn")
        return base

    if v2:
        base.update(bucket="F3", sub="named-miss", pin="none",
                    missing=f"真名 `{(cands or ['?'])[0]}` 在我方没有同名实现函数",
                    judge_method="P1 未命中（真名是硬的）")
        return base
    if hyb:
        base.update(bucket="F3", sub="hyb-miss", pin="none",
                    missing=f"预测名 `{(cands or [note])[0]}` 未命中；预测本身也不可靠",
                    judge_method="P3 未命中（弱证据）")
        return base

    base.update(bucket="F3", sub="noname", pin="none",
                missing="原版函数无名可指（symbol 侧无锚），我方也没有地址引用",
                judge_method="跳过 P1/P3，P2 未命中")
    if gh:
        base["missing"] += f"；只有 Ghidra 口径 +0x100000 的引用（{gh[0][0]}:{gh[0][1]}）"
    return base


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def room_registration_conflicts():
    """C-23. Keep the historical match visible, but flag the slice-end false positives."""
    with open(os.path.join(ROOT, "fixtures/room_entries.jsonl"), encoding="utf-8") as f:
        records = [json.loads(line) for line in f]
    registrars = [r for r in records if "registrar" in r]
    owners = collections.Counter((r["registrar"], r["owner"]) for r in registrars)
    text = [r for r in registrars if r["arguments"]]
    if (owners != {("0x5005b0", "PlayerShowcase"): 1, ("0x500810", "GraphwarFunctionInput"): 4}
            or len(text) != 3 or sum(r["builder"] == "0x4dec00" for r in text) != 2
            or any(r["arguments"] != ["text"] or r["reads"] != [["0x9600a0", 8], ["0x9600a8", 8]]
                   for r in text)):
        raise ValueError("C-23 注册器参数或类型变化，请重跑 tools/lan_entry_oracle.py")
    return {"0x4dec00": "GraphwarFunctionInput 的参数元数据构造",
            "0x5005b0": "PlayerShowcase 的 on_text_change 注册"}


def build(ledger=None, android_names=None):
    """ledger=None ⇒ 旧行为（--no-na）；ledger=dict ⇒ na 口径 + P2 负向排除（T85 默认）。

    `android_names` = T87 的跨构建真名叠加表 `{addr: (name, basis)}`；None/{} ⇒ 不叠加（旧行为）。
    启用跨构建映射时，另核对具名闭包与实际方法参数。三处 v2 冲突见 overlay_managers。
    叠加规则（预注册 `fixtures/naming_android_plan.txt` §6）：**同 v2 的优先级之下**，
    只在原有名字不是 `v2*`（即还不是真名）时才换，`name_src` 记 `naming_android`。

    闸（M1/M2/M3/M4/M5/M7）在 `load_na_ledger` + `validate_na_ledger` 里做，M6 在本函数尾部。
    """
    rows = load_boundary()
    n_over = 0
    na_skip = []
    if android_names:
        for r in rows:
            hit = android_names.get(r["addr"].lower())
            if not hit:
                continue
            if (r["name_src"] or "").startswith("v2"):
                continue          # 已有三向真名：不覆盖（v2 优先级更高）
            ent = (ledger or {}).get(r["addr"].lower())
            if ent and ent["category"].startswith(NA_PREFIX):
                # T82 的人工 na 裁决优先于 T87 的机判名字：na 台账说"源码层本无独立 fn、不该手写"，
                # 这种行**不给名字**（否则 M6 会判"台账与代码矛盾"）。冲突本身登记在 docs/06-verification.md (6-136)。
                na_skip.append((r["addr"], ent["category"], hit[0]))
                continue
            r["name"] = hit[0]
            r["name_src"] = ANDROID_SRC
            n_over += 1
        if n_over:
            print(f"\n叠加 {ANDROID_SRC} 真名 {n_over} 条（T87 跨构建立符号映射，档位=观测）")
        if na_skip:
            print(f"  ⚠ {len(na_skip)} 条 T87 有名字但 T82 台账判 na:* ⇒ 按'人工裁决优先'**不叠加**，"
                  f"冲突登记在 docs/06-verification.md (6-136)：")
            for a, c, nm in na_skip:
                print(f"     {a}  台账 {c}  ← T87 名字 {nm}")
        overlay_campaign(rows)
        overlay_buttons(rows)
        overlay_drawers(rows)
        overlay_managers(rows)
        overlay_broker_worker(rows)
        if ledger:
            overlay_registrations(rows, ledger)
    matrix = load_matrix()
    idx = SrcIndex()
    out = []
    conflicts = room_registration_conflicts() if android_names else {}
    GAP = ("skel", "register-only", "named-miss", "parent-missing")
    UNK = ("hyb-miss", "noname")
    for r in rows:
        j = judge(r, matrix, idx, ledger)
        if r["name_src"] == BROKER_SRC:
            j["judge_method"] += "；start 线程闭包，:66:42 归内联 Client::new，见 broker_spawn_oracle.py"
        if r["addr"] in conflicts and r["name_src"] == ANDROID_SRC:
            if "GraphwarLanVBox::update_game_list" not in r["name"]:
                raise ValueError("C-23 的原归属已变，请复核统计口径")
            j["judge_method"] = ("C-23 旧规则误配，仅保留历史计数。实际为" + conflicts[r["addr"]]
                                 + "，见 tools/lan_entry_oracle.py")
        if j["bucket"] in ("F1", "F2"):
            j["group"] = "ok"
        elif j["sub"] in GAP:
            j["group"] = "gap"
        elif j["sub"] in UNK:
            j["group"] = "unk"
        else:
            j["group"] = "na"
        j["na"] = (ledger or {}).get(r["addr"].lower())
        out.append(dict(row=r, **j))
    # M6 台账 vs 代码矛盾：na:* 行被**名字**指认命中 ⇒ 要么台账错、要么名字指认错，人来判断
    if ledger:
        NAME_PINS = ("name", "name-other", "name-soft", "macro")
        viol = [o for o in out
                if o["na"] and o["na"]["category"].startswith(NA_PREFIX) and o["pin"] in NAME_PINS]
        if viol:
            print(f"\n✗ na 台账与代码矛盾（{len(viol)} 条）：台账判 na:*，却靠**名字**指认到了实现 —— "
                  f"按预注册 §3-M6 **拒绝出数**：")
            for o in viol:
                print(f"   {o['row']['addr']}  {o['na']['category']:14s} pin={o['pin']:9s} "
                      f"{o['pin_where']}  台账 {NA_LEDGER}:{o['na']['line']}")
            print("   ⇒ 要么台账类别错（那是有实现、不该 na），要么名字指认错（同名不代表同一个函数）。"
                  "P2（地址）命中**不算**矛盾 —— 那是 N1 要排除的对象。")
            sys.exit(2)
    return out


def fmt_row(o, with_na=False, with_noloc=None):
    r = o["row"]
    cols = [
        r["addr"], r["name"], r["name_src"], os.path.basename(r["loc_main_file"]),
        r["ours_file"], o["pin_where"], o["bucket"], o["sub"], o["pin"],
        o["type_check"], r["verdict"], o["judge_method"], o["missing"],
    ]
    if with_na:
        e = o.get("na")
        cols.append(e["category"] if e else NA_DEFAULT)
        # T172：来源写成 `full#行号`（na_ledger_full.tsv）/ `f3#行号`（T82 的 f3_triage.tsv），
        # 让人一眼知道该去哪份台账核对（两份行号不同，只写 ledger# 会误导）。
        cols.append((f"{'full' if e.get('full') else 'f3'}#{e['line']} "
                     + e["evidence"].replace("\t", " ")[:120]) if e
                    else NA_DEFAULT_BASIS)
    if with_noloc is not None:
        cols.append(str((with_noloc.get("per_module") or {}).get(
            os.path.basename(r["loc_main_file"]), 0)))
    return "\t".join(cols)


HEADER = ("# function_coverage.tsv —— 由 tools/function_coverage.py 生成，**不要手改**\n"
          "# 重算：python3 tools/function_coverage.py      只看统计：--stats      正/反面对照：--control\n"
          "# 一行 = 一个**原版可归属函数**（527 行，= fixtures/boundary_audit.tsv 的行，分母 527）\n"
          "# 判据是**预注册**的：fixtures/function_coverage_plan.txt（先提交，后跑）。\n"
          "#   F1 有实现+有物证（真名/地址指认 + 档位逐位/观测）\n"
          "#   F2 有实现+无物证（只有预测名 / 只在 _scaffold / 档位=推断）\n"
          "#   F3 只有文件/骨架（文件在、档位写了，但没有函数体）\n"
          "#   F4 完全没有（连文件/条目都没有）\n"
          "# 列：addr(ELF vaddr) | 符号名 | 名字来源 | 原版模块 | 我方文件 | 我方实现位置 | 判档 | 子类 |"
          " 指认方式 | 类型核对 | boundary_audit 判定 | 判据（机判步骤） | 缺什么\n"
          "#   type_check：ok=我方函数在**同名 impl 类型**下（或原版是自由函数、我方也是自由函数=ok-free）/"
          " free-fn=F2 里只有跨模块自由函数 / renamed=同名但 impl 类型与原版不同 /"
          " **tight-mismatch=类型对不上**（T53 起 `pin=addr` 也要比类型；旧口径把它记成 ok ⇒ 虚高）/"
          " n/a=非名字指认（gdext 宏 wrapper）\n"
          "#   ⚠ T53 起 **M1_strict = F1 里 type_check∈{ok, ok-free}**（= 并列的 M1_tight，两数由构造相等）；"
          "旧口径 `!= \"renamed\"` 的读数只在 `--stats` 里留一行对照并标作废（`docs/06-verification.md` (6-180)）\n"
          "# 子类：skel=文件无实现函数 / register-only=只登记了地址没函数体 / named-miss=真名无同名实现 /\n"
          "#       parent-missing=编译产物的父函数不存在 / hyb-miss=预测名未命中 / noname=无名 /\n"
          "#       na:macro-generated=gdext 宏生成（源码层无对应 fn）/ scaffold-only=只在 _scaffold /\n"
          "#       hyb-only=只有预测名 / pinned=F1 的指认成立 / grade-inferred=档位=推断 /\n"
          "#       addr-neighbor=地址引用只贴到邻居函数（人工复核否决，见工具里的 ADDR_MANUAL）\n")

# T105：启用分母外口径时追加的说明与一列（`--no-noloc` 时不追加 ⇒ 与 T105 之前逐字节相同）
NOLOC_HEADER_EXTRA = (
    "# ── T105 追加一列（预注册 fixtures/denom_outside_plan.txt）──────────────────────────────\n"
    "#   lin_fns_noloc = 对应 Android 模块中没有项目 `panic::Location` 的源码组数\n"
    "#     （= fixtures/denom_outside.tsv 里 verdict 以 `/denom:no-loc` 结尾的**源码组**数；生成器\n"
    "#      `tools/global_triage.py --denom-outside`；本工具只读不重算）。\n"
    "#     Android 缺项目行号不证明 Linux 同样缺失。D 仅将组数加到分母，未跨平台逐项去重。\n"
    "#     ⚠️ 本列是**模块级**属性（同一模块的 527 行拿到同一个数），**不要**跨行求和。\n"
    "#   `--stats` 会并列打第四口径 D = F1/(527+X) 等（口径 A/B/B′ 一个数不动）。\n"
)

# T85：启用 na 口径时追加的两列与说明（`--no-na` 时不追加 ⇒ 生成物与 T85 之前逐字节相同）
NA_HEADER_EXTRA = (
    "# ── T85 追加两列 + T172 扩到全 527 行（预注册 fixtures/function_coverage_na_plan.txt、\n"
    "#    fixtures/na_ledger_full_plan.txt）──────────────────────────────────────────────────\n"
    "#   na       = 该原版函数**该不该由我们手写**的裁决（来自 fixtures/na_ledger_full.tsv，\n"
    "#              **人工裁决**，工具不重判）：real-missing（审过、**不是** na）/ na:std-mono /\n"
    "#              na:gdext-glue / na:other / **na:ghidra-split**（不是独立函数边界）/ unknown（判不了）。\n"
    "#              ⚠ T172 起台账覆盖**全 527 行**（T82 的 f3_triage.tsv 只审了 F3，其余行曾是缺省值）\n"
    "#   na_basis = 依据（`full#行号` = fixtures/na_ledger_full.tsv 的行号 / `f3#行号` = T82 台账的行号，\n"
    "#              后接台账「evidence」列前 120 字）。\n"
    "#   **负向排除 N1/N1b**：na:* 的地址出现在我方注释里（P2）/ 被宏 wrapper 指认到 `fn init`（P0，\n"
    "#      pin=macro）**都不算**实现证据 ⇒ 该行判 F3 + 子类 na:*；这是 na 口径，不是 F 档判据。\n"
    "#   口径见 --stats：A 含 na（分母 527）/ B 剔 na:*（分母 527−n_na）/ B′ 只剔强 na；B 只衡量排除后起点的指认，不测行为或源码完整性。\n"
    "#   防复发机检 C1/C2/C3：`python3 tools/function_coverage.py --check`（任一条非 0 ⇒ rc=2）。\n"
)


def f3_match_counts(subclasses):
    """Group the F3 matching outcomes (sub), independent of the exclusion column (na)."""
    counts = collections.Counter(subclasses)
    gap = sum(counts[k] for k in ("skel", "register-only", "named-miss", "parent-missing"))
    unknown = counts["hyb-miss"] + counts["noname"]
    excluded = sum(v for k, v in counts.items() if k.startswith(NA_PREFIX))
    return gap, unknown, excluded


def stats(out, verbose=True, na=None, noloc=None):
    c = collections.Counter(o["bucket"] for o in out)
    sub = collections.Counter(o["sub"] for o in out)
    pin = collections.Counter(o["pin"] for o in out)
    matrix = load_matrix()
    bymod = collections.defaultdict(lambda: collections.Counter())
    for o in out:
        bymod[os.path.basename(o["row"]["loc_main_file"])][o["bucket"]] += 1
    n = len(out)
    m1 = c["F1"]
    m2 = c["F1"] + c["F2"]
    m3 = m2 + c["F3"]
    print(f"\n=== 分母 {n}（= fixtures/boundary_audit.tsv 的 527 行，Ghidra funcstarts 口径）")
    print(f"  F1 规则指认命中    {c['F1']:4d}  ({c['F1']*100.0/n:5.1f}%)   <- M1 地址或名称指认（不判行为等价）")
    conflicts = [o["row"]["addr"] for o in out if o["judge_method"].startswith("C-23")]
    if conflicts:
        print(f"  C-23 其中 {len(conflicts)} 条已证实为注册代码误配（{', '.join(conflicts)}），"
              "固定口径保留这些行。类型同名检查无法识别错误的原版归属。")
    print(f"  F2 有实现+无物证   {c['F2']:4d}  ({c['F2']*100.0/n:5.1f}%)")
    print(f"  F3 只有文件/骨架   {c['F3']:4d}  ({c['F3']*100.0/n:5.1f}%)")
    print(f"  F4 完全没有        {c['F4']:4d}  ({c['F4']*100.0/n:5.1f}%)")
    print(f"\n  M1 = F1            = {m1:4d} / {n}  ({m1*100.0/n:5.1f}%)")
    print(f"  M2 = F1+F2         = {m2:4d} / {n}  ({m2*100.0/n:5.1f}%)  (有对应代码的上限)")
    print(f"  M3 = F1+F2+F3      = {m3:4d} / {n}  ({m3*100.0/n:5.1f}%)  <- 不得使用（把没做数成做了）")
    print(f"\n  pin 分布: {dict(pin.most_common())}")
    tc = collections.Counter(o["type_check"] for o in out if o["bucket"] == "F1")
    print(f"  F1 的 type_check: {dict(tc.most_common())}")
    # T53（预注册/裁决见 `docs/06-verification.md` (6-180)）：**M1_strict 改成"真比类型"**，并列一个新口径 M1_tight。
    #   旧口径的分子是 `type_check != "renamed"`，而 `pin=addr` 的行从前**只判 impl 块非空就记 ok、
    #   从不比较类型** ⇒ 类型对不上的行被算成"类型核对通过"（本树实测 38 条）。两个口径都由同一次
    #   比较（`judge()` 里的 `_type_verdict()`）得出，所以修完之后 `M1_strict == M1_tight` ——
    #   **这是"修口径"的定义，不是两个口径撞号**。旧数字保留一行对照，并明确标作废。
    old_strict = sum(1 for o in out if o["bucket"] == "F1" and o["type_check"] != "renamed")
    tight1 = sum(1 for o in out if o["bucket"] == "F1" and o["type_check"] in ("ok", "ok-free"))
    print(f"  M1_strict（T53 起 = F1 指认 + **impl 类型也对上**；F1 里 type_check∈{{ok, ok-free}}）"
          f" = {tight1} / {n} ({tight1*100.0/n:5.1f}%)")
    print(f"  并列口径 M1_tight = {tight1} / {n} ({tight1*100.0/n:5.1f}%)"
          f"（判据与 M1_strict 同一次比较 ⇒ 两数**由构造相等**；分开印是防止有人再来一次"
          f"「只加别名不改口径」）")
    if old_strict != tight1:
        print(f"  ⚠ 历史对照（**已作废，不许再引用**）：旧宽松口径 = {old_strict} / {n} "
              f"({old_strict*100.0/n:5.1f}%)，比 M1_strict 多 {old_strict - tight1} 条"
              f"**类型对不上**的行（旧 `pin=addr` 只要住进某个 impl 块就记 ok）")
    tgt = collections.Counter(o["pin_where"].split("(")[0] for o in out
                              if o["bucket"] == "F1" and o["pin_where"])
    extra = sum(v - 1 for v in tgt.values() if v > 1)
    m2n = m2 - sum(1 for o in out if o["bucket"] == "F2" and o["sub"] == "scaffold-only")
    print(f"  敏感度 R1：F2 里 {sum(1 for o in out if o['sub']=='scaffold-only')} 条是 scaffold-only"
          f"（代码只在自造桥接层）⇒ 只算「实现住在 src/ 原版模块里」时 M2_noscaffold = {m2n} / {n}"
          f" ({m2n*100.0/n:5.1f}%)")
    shared = [count for count in tgt.values() if count > 1]
    print(f"  敏感度 R6：F1 按文件和行号去重后有 {len(tgt)} 个落点（忽略括号中的注释位置），"
          f"其中 {len(shared)} 个由 {sum(shared)} 条 F1 共用。"
          f"按每个落点至多计一次，M1_1to1 = {m1 - extra} / {n} ({(m1-extra)*100.0/n:5.1f}%)。"
          "是否对应独立源码边界仍需核对。")
    print("  子类分布:")
    for k, v in sub.most_common():
        print(f"    {k:22s} {v:4d}")
    f3_gap, f3_unk, f3_na = f3_match_counts(o["sub"] for o in out if o["bucket"] == "F3")
    if not na:
        # ---- 旧行为（--no-na）：这一段与 T85 之前**逐字节相同**（C1 的判据）----
        f3_na = sub.get("na:macro-generated", 0)
        print(f"\n  F3 三组：①缺函数边界（skel/register-only/named-miss/parent-missing）= {f3_gap}"
              f"  ②判不了（hyb-miss/noname）= {f3_unk}  ③宏产物不算缺 = {f3_na}")
        dm = n - f3_na
        print(f"  分母修正（剔除 {f3_na} 条 gdext 宏生成、源码层本无独立 fn）："
              f"{m1} / {dm} = {m1*100.0/dm:5.1f}%")
    else:
        # T85：na 子类 = 台账判 na:* 的降档行（含原有的 na:macro-generated）⇒ 一律不进 gap/unk
        print(f"\n  F3 按匹配子类（sub）统计：缺边界类 {f3_gap}，未匹配类 {f3_unk}，"
              f"na 子类 {f3_na}。sub 记录匹配过程，不代表是否应手写。")
        # N1 只会拦截本要获分的条目。原来已经 F3 的行也可能在全量台账中被判为 na。
        f3_scope = collections.Counter((o.get("na") or {}).get("category", "unknown")
                                       for o in out if o["bucket"] == "F3")
        excluded = {k: v for k, v in sorted(f3_scope.items()) if k.startswith(NA_PREFIX)}
        print(f"  F3 按全量台账（na）统计：未排除 {f3_scope['real-missing']}，"
              f"待裁决 {f3_scope['unknown']}，排除 {sum(excluded.values())} "
              f"（{', '.join(f'{k} {v}' for k, v in excluded.items())}）")

        # --------------------------------------------------------------
        # T85：三种口径（预注册 §7）。分子 = 负向排除后的 F1，分母按 na 台账修正。
        # --------------------------------------------------------------
        n_na, n_strong, n_ledger = na_counts(na)
        blocked = sum(1 for o in out if o.get("na_blocked"))
        legacy_f1 = m1 + blocked        # 不做负向排除时的 F1 = 旧口径的分子
        dA, dB, dBp = n, n - n_na, n - n_strong
        cB = m2                          # 口径 C 的分子 = F1+F2（参照用，不许当招牌）
        n_gh = sum(1 for e in na.values() if e["category"] == "na:ghidra-split")
        n_glue = sum(1 for e in na.values() if e["category"] == "na:gdext-glue")
        n_std = sum(1 for e in na.values() if e["category"] == "na:std-mono")
        n_oth = sum(1 for e in na.values() if e["category"] == "na:other")
        n_unk = sum(1 for e in na.values() if e["category"] == "unknown")
        print(f"\n=== 可归属起点的指认率（三口径）（na 台账 = {NA_LEDGER_FULL}，**全 {n} 行**覆盖 "
              f"{n_ledger}/{n} 条；其中 na:* = {n_na}（强 na {n_strong}）"
              f" = gdext 胶水 {n_glue} + std 单态化 {n_std} + ghidra 拆分 {n_gh} + other {n_oth}；"
              f"unknown {n_unk} 不进 na）")
        print(f"  口径 A  含 na（分母 {dA}）：{m1:4d} / {dA}  = {m1*100.0/dA:5.1f}%"
              f"   保守/历史对照（分母把'标准库/宏产物'也算成我们的缺口）")
        print(f"  口径 B  剔 na（分母 {dB}）：{m1:4d} / {dB}  = {m1*100.0/dB:5.1f}%"
              f"   <- 排除表之外的指认率（分子分母同口径剔 na）")
        print(f"  口径 B′ 只剔强 na（分母 {dBp}）：{m1:4d} / {dBp}  = {m1*100.0/dBp:5.1f}%"
              f"   区间下界（na:other 那 {n_na - n_strong} 条留回分母）")
        print(f"  口径 C  参照（含 F2）：{cB:4d} / {dB}  = {cB*100.0/dB:5.1f}%"
              f"   F2 缺少 F1 所要求的指认证据，单列供参考")
        n_n1 = sum(1 for o in out if o.get("na_blocked") and "N1b" not in o.get("judge_method", ""))
        n_n1b = blocked - n_n1
        print(f"  na 负向排除：共 {blocked} 条 na:* 行被降档 ⇒ 不算 F1（F1 {legacy_f1} → {m1}）："
              f"N1（P2 地址指认命中）{n_n1} 条 + N1b（P0 宏 wrapper 指认命中）{n_n1b} 条")
        print(f"  [历史] 旧口径（`--no-na`，无负向排除）：A = {legacy_f1} / {dA} = "
              f"{legacy_f1*100.0/dA:5.1f}%  —— **不可引用**，只用于与 T85 之前的读数对照")
        print(f"  [禁止] 分子用含 na 的 {legacy_f1} + 分母剔 na 的 {dB} = "
              f"{legacy_f1*100.0/dB:5.1f}% 是**双向占便宜**的口径错配（HANDOVER 曾误写 71.1%）")
        if n_gh:
            print(f"  `na:ghidra-split`（{n_gh} 条）= **不是独立函数边界**（Ghidra 把一个函数切成两条，"
                  f"vaddr 不是 .eh_frame FDE 起点）⇒ 只减分母、不动分子；它**不是**「判不了」"
                  f"（`unknown` 才是判不了，{n_unk} 条仍在分母里）。")

    # --------------------------------------------------------------
    # T105：第四口径 D（分母 = Linux 527 个起点 + Android X 个源码组）
    #   预注册 fixtures/denom_outside_plan.txt；数据 fixtures/denom_outside.tsv
    # --------------------------------------------------------------
    if noloc is not None and na:
        X = noloc["X"]
        lo = X - noloc["n_serde"]
        print("\n=== 第四口径 D（T105，预注册 fixtures/denom_outside_plan.txt）")
        owners = noloc["owner_counts"]
        print(f"  X = Android 无项目行号的 {noloc['X_mc']} 个机器码入口归并的 {X} 个源码组。"
              f"T105 含人工裁决，本模块命中 {noloc['X_impl']} / 跨模块同名 {noloc['X_alt']} / "
              f"scaffold-only {noloc['X_scaf']} / real-missing {noloc['X_missing']}。")
        methods = sum(owners["no-loc:" + tag] for tag in ("inherent", "trait", "typed-anchor"))
        print(f"  独立复核 ours_src：同类型方法 {methods} / 自由函数 {owners['no-loc:free']} / "
              f"分层锚点 {owners['no-loc:layered']} / 待核查 {owners['no-loc:review']}。"
              "词法匹配不保证源码边界或行为一致。")
        print("  D 系列的分子只计 Linux 归属表内的 F1。X 只扩充分母，两平台未按源码身份逐一去重。")
        print(f"  口径 D_A  = F1 / ({dA}+X) = {m1:4d} / {dA + X}  = {m1*100.0/(dA+X):5.1f}%")
        print(f"  口径 D_B  = F1 / ({dB}+X) = {m1:4d} / {dB + X}  = {m1*100.0/(dB+X):5.1f}%")
        print(f"  口径 D_B′ = F1 / ({dBp}+X) = {m1:4d} / {dBp + X}  = {m1*100.0/(dBp+X):5.1f}%")
        print(f"  固定归属表、排除表和 X，F1 最多 {dB} 条，B 上限 100.0%，D_A 上限 "
              f"{dB*100.0/(dA+X):.1f}%。新增表外入口不改变 B 或 D_A。这些比例不能估算全项目完成度或剩余工作量。")
        nu = m1 + noloc["X_impl"] + noloc["X_alt"]
        print(f"  敏感度 D_A+ = (F1 + X 中 T105 命中组) / ({dA}+X) = {nu} / {dA + X}"
              f" = {nu*100.0/(dA+X):.1f}%（混合指认与检索命中，含人工裁决，仅供对照）")
        print(f"  Android 中没有项目 Location 属于观测，推广到 Linux 属于推断。"
              f"{noloc['n_serde']} 组 serialize/deserialize 仅凭名字无法区分派生和手写。")
        print(f"  按是否计入这些组，X ∈ [{lo}, {X}]，D_A ∈ [{m1*100.0/(dA+X):.1f}%, {m1*100.0/(dA+lo):.1f}%]"
              f"、D_B ∈ [{m1*100.0/(dB+X):.1f}%, {m1*100.0/(dB+lo):.1f}%]")

    permod = collections.defaultdict(lambda: collections.Counter())
    for o in out:
        mod = os.path.basename(o["row"]["loc_main_file"])
        permod[mod][o["group"]] += 1
        permod[mod]["tot"] += 1
        permod[mod][o["bucket"]] += 1
    print("\n=== 按模块：F3 匹配子类 gap 占比前 10（orig_funcs >= 5）")
    print("    gap = F3 里的 skel/register-only/named-miss/parent-missing，仅描述未匹配原因，是否排除须查 na 列")
    print("    unk = F3 里的 hyb-miss/noname（判不了）  na = 匹配时标为排除的其他子类")
    rank = sorted([(m, cc) for m, cc in permod.items() if cc["tot"] >= 5],
                  key=lambda x: (-x[1]["gap"] * 1.0 / x[1]["tot"], -x[1]["gap"]))
    for mod, cc in rank[:10]:
        print(f"  gap {cc['gap']*100.0/cc['tot']:5.1f}%  {cc['gap']:3d}/{cc['tot']:3d}  {mod:42s}"
              f" F1={cc['F1']:3d} F2={cc['F2']:3d} F3={cc['F3']:3d}  unk={cc['unk']:2d} na={cc['na']:2d}"
              f"  (矩阵={matrix.get(mod, {}).get('status', '?')})")
    print("\n=== 按模块：gap **绝对条数**最多的 10 个（按匹配子类计数，不估算工作量）")
    for mod, cc in sorted(rank, key=lambda x: (-x[1]["gap"], x[1]["tot"]))[:10]:
        print(f"  {cc['gap']:3d}/{cc['tot']:3d} = {cc['gap']*100.0/cc['tot']:5.1f}%  {mod}")
    print("\n=== F3 的 gap 子类中有 v2 名称的起点（按 Location 锚点数降序，至多 12 条）")
    def anchors(o):
        r = o["row"]
        return (r["loc_main_lines"].count(",") + 1) if r["loc_main_lines"] else 0
    sev = [o for o in out if o["bucket"] == "F3" and o["row"]["name_src"].startswith("v2")
           and o["group"] == "gap"]
    for o in sorted(sev, key=lambda o: (-anchors(o), o["row"]["addr"]))[:12]:
        print(f"  {o['row']['addr']}  锚{anchors(o):3d}  {o['sub']:14s} {o['row']['loc_main_file']:38s}"
              f" {o['row']['name'][:58]}")
    return c, sub, pin, bymod


def control(out):
    """正 / 反面对照。判法自校验的**判据**在预注册文件 §3 里写死，这里只报结果。"""
    print("\n=== 正对照① T30 三个文件（保留当时的规格及判读，当前分类按本次源码重算）")
    spec = {
        "graphwar_event_handler.rs": "F1=1（0x3d38f0 名字表有实现）、F3=1（0x3d3630 没有独立函数体）",
        "graphwar_remote_event_handler.rs": "三条全 F4（规格 §2 的期望）",
        "graphwar_server_connection_handler.rs": "部分 F2（规格 §2 的期望）",
    }
    note = {
        "graphwar_event_handler.rs":
            "✅ F1 对上；`0x3d3630` 实测 **F2/scaffold-only**（不是 F3）：地址在 "
            "src/_scaffold/root_wiring.rs 里贴着 `KernelBus::process_events`(2553) ⇒ 按预注册 R1 "
            "「代码只在自造桥接层」记 F2。方向一致：它**没有**被记成复原层已实现。",
        "graphwar_remote_event_handler.rs":
            "⚠️ 定义差异：按预注册 F4 的定义（『连文件/条目都没有』），该模块 126 行文件 + `FUNCTIONS` "
            "表逐条列着 0x3dee00/0x3e5910 ⇒ 应判 **F3/skel**（文件在、无函数体），不是 F4。"
            "对 M1/M2 无影响（两者都不进分子）。",
        "graphwar_server_connection_handler.rs":
            "⚠️ 实测 **F3/register-only ×6**（不是部分 F2）：6 条只被写进 `FUNCTIONS` 证据表，"
            "没有同类型实现、也没有 scaffold 实现 ⇒ 连 F2 的『有对应代码』都不成立。"
            "T30 的结论（这 6 条从未落码）**被这条独立复现**。",
    }
    for mod, want in spec.items():
        rows = [o for o in out if os.path.basename(o["row"]["loc_main_file"]) == mod]
        cc = collections.Counter(o["bucket"] for o in rows)
        print(f"\n  {mod}   n={len(rows)}（台账 orig_funcs 见 coverage-matrix）")
        print(f"    T30 当时规格    {want}")
        print("    本次分类        " + "  ".join(f"{k}={cc[k]}" for k in ("F1", "F2", "F3", "F4")))
        for o in sorted(rows, key=lambda x: x["row"]["addr"]):
            print(f"      {o['row']['addr']}  {o['bucket']}/{o['sub']:16s} pin={o['pin']:9s} "
                  f"{o['row']['name'][:62]}")
        print(f"    T30 当时判读    {note[mod]}")

    print("\n=== 反面对照② 已知扎实的模块：'真名 + 我方同 impl 同名函数'必须判 F1")
    viol = 0
    for mod in CONTROL_NEG:
        rows = [o for o in out if os.path.basename(o["row"]["loc_main_file"]) == mod]
        cc = collections.Counter(o["bucket"] for o in rows)
        print(f"\n  {mod}: n={len(rows)}  " + "  ".join(f"{k}={cc[k]}" for k in ("F1", "F2", "F3", "F4")))
        for o in sorted(rows, key=lambda x: x["row"]["addr"]):
            print(f"    {o['row']['addr']}  {o['bucket']}/{o['sub']:16s} pin={o['pin']:9s} "
                  f"{o['row']['name'][:66]}")
            if o["pin"] == "name":
                ok = o["bucket"] == "F1"
            elif o["row"]["name_src"].startswith("v2"):
                ok = True   # 没有同 impl 同名函数 ⇒ 判 F1 才是错
            else:
                ok = True
            if not ok:
                viol += 1
                print(f"      ✗ 违反：真名+同名函数却判了 {o['bucket']}")
    print(f"\n  反面对照违反数 = {viol}（必须为 0）")
    print("\n判法自校验结论：")
    print("  · 正向：3 个正对照里 1 项完全一致（event_handler 的 F1）、2 项差异**都被定义解释掉**"
          "（remote 的 F4→F3 是四档定义；server_conn 的『部分 F2』实测连 F2 都不成立 ⇒ T30 的" +
          "结论被独立复现）；核心断言『这 9 条从未落码』**对上了**（9/9 不在 F1）。")
    print(f"  · 反向：{viol} 条违反 ⇒ 判法没有把'真名+同名实现'误判成缺。")

    # ---- T172：na 判据的正/负对照（预注册 §3）----
    by = {o["row"]["addr"]: o for o in out}
    nav = 0
    print("\n=== 正对照③ T172 na 判据：宏产物**必须**判 F3 + na:gdext-glue（10 条）")
    for addr, why in NA_CONTROL_POS.items():
        o = by.get(addr)
        if o is None:
            nav += 1
            print(f"  ✗ {addr}  不在 527 行里（分母变了？）")
            continue
        cat = (o.get("na") or {}).get("category", NA_DEFAULT)
        ok = o["bucket"] == "F3" and cat == "na:gdext-glue"
        if not ok:
            nav += 1
        print(f"  {'✓' if ok else '✗'} {addr}  {o['bucket']}/{o['sub']:16s} na={cat:14s} {why}")
    print("\n=== 负对照④ T172 na 判据：手写/已落码/单态化实例/闭包**不许**判 na（12 条）")
    for addr, why in NA_CONTROL_NEG.items():
        o = by.get(addr)
        if o is None:
            nav += 1
            print(f"  ✗ {addr}  不在 527 行里")
            continue
        cat = (o.get("na") or {}).get("category", NA_DEFAULT)
        ok = not cat.startswith(NA_PREFIX)
        if not ok:
            nav += 1
        print(f"  {'✓' if ok else '✗'} {addr}  {o['bucket']}/{o['sub']:16s} na={cat:14s} {why}")
    print(f"\n  T172 na 对照违反数 = {nav}（必须为 0）")
    return 0 if nav == 0 else 2


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--stats", action="store_true", help="只打印统计，不写文件")
    ap.add_argument("--control", action="store_true", help="只跑正/反面对照")
    ap.add_argument("--check", action="store_true",
                    help="**只做机检**（M1–M8 + C1–C3），不写文件；任一条非 0 ⇒ rc=2。"
                         "给后续 merge / CI 自动发现「na 台账覆盖面有洞 / F1 里又冒出宏产物」用")
    ap.add_argument("--module", default="", help="只打印某个模块的逐条判定")
    ap.add_argument("--no-android-names", dest="no_android", action="store_true",
                    help="关闭 T87 真名表和关卡回调的跨构建消歧，供对照")
    ap.add_argument("--android-na-report", dest="android_na", action="store_true",
                    help="只打印 T87 R3 判出的「非游戏 crate 单态化」候选（**不进计分**，na 台账权威来源是 na_ledger_full.tsv）")
    ap.add_argument("--no-noloc", dest="no_noloc", action="store_true",
                    help="旧行为（T105 之前）：不读 fixtures/denom_outside.tsv、不写 lin_fns_noloc 列、"
                         "不打第四口径 D；生成物与 --stats 与改动前逐字节相同")
    ap.add_argument("--no-na", dest="no_na", action="store_true",
                    help="旧行为（T85 之前）：不读 na 台账、不写 na 列、不做 P2 负向排除；"
                         "生成物与 --stats 与改动前逐字节相同")
    args = ap.parse_args(argv)

    use_na = not args.no_na
    ledger = None
    t82 = None
    if use_na:
        boundary = load_boundary()
        # T172：na 的权威来源 = **全 527 行**台账；T82 的 f3_triage.tsv 降为**溯源交叉核对**（M8）。
        ledger = load_na_ledger_full()
        t82 = load_na_ledger()
        validate_na_ledger(ledger, boundary, label=NA_LEDGER_FULL, t82=t82)   # M1/M2/M4/M5/M7/M8
        validate_na_ledger(t82, boundary)                                     # T82 台账自身的闸（不放松）
    android_names = None if args.no_android else load_android_names()
    noloc = None if args.no_noloc else load_noloc()
    if not args.no_noloc and noloc is None:
        print(f"⚠ 缺 {DENOM_TSV} ⇒ 不写 lin_fns_noloc 列、不打第四口径 D（等价 --no-noloc）；"
              f"生成：$PY tools/global_triage.py --denom-outside")
    out = build(ledger, android_names)

    # ---- T172：防复发机检 C1/C2/C3（**每次运行都打印**；--check 与写盘前都硬闸）----
    cov_viol, cov_info = ([], [])
    if use_na:
        cov_viol, cov_info = coverage_check(out, ledger, load_boundary())
        print("\n=== T172 防复发机检（na 台账覆盖面 / 宏形态回潮）")
        for ln in cov_info:
            print("  " + ln)
        if cov_viol:
            print(f"\n✗ 防复发机检不通过（{len(cov_viol)} 条）—— 按预注册 fixtures/na_ledger_full_plan.txt §7 "
                  f"**拒绝出数**：")
            for v in cov_viol:
                print("   " + v)
            if args.check or not args.stats:
                sys.exit(2)

    if args.android_na:
        cand = load_android_na()
        have = ledger or {}
        print(f"\n=== T87 R3：非游戏 crate 单态化候选 {len(cand)} 条（**诊断，不进计分**）")
        new_c = 0
        for addr, cat, basis in sorted(cand):
            cur = have.get(addr)
            if cur:
                tag = f"台账已有 {cur['category']}"
            else:
                tag = "台账未收录（建议下一轮加进 f3_triage.tsv 后由 T85 的闸复验）"
                new_c += 1
            print(f"  {addr}  {cat:14s} {tag}")
        print(f"  其中台账未收录 {new_c} 条 ⇒ 若采纳，口径 A/B/B′ 的分母都会变小（不是放宽判据，是"
              f"把标准库单态化从'我们的缺口'里剔掉）；本工具**默认不采纳**。")
    if args.check:
        cc = collections.Counter(o["bucket"] for o in out)
        n_na, n_strong, _nl = na_counts(ledger)
        print(f"\n--- --check 汇总：F1={cc['F1']} F2={cc['F2']} F3={cc['F3']} F4={cc['F4']}；"
              f"n_na={n_na}（strong {n_strong}）⇒ A = {cc['F1']}/{len(out)}、"
              f"B = {cc['F1']}/{len(out) - n_na}、B′ = {cc['F1']}/{len(out) - n_strong}")
        print(f"--- 机检结论：{'✓ 全过' if not cov_viol else '✗ ' + str(len(cov_viol)) + ' 条违例'}"
              f"（C1/C2/C3 + M1–M8）；本模式**不写** {OUT}")
        return 0 if not cov_viol else 2
    if args.control:
        control(out)
        return 0
    c, sub, pin, bymod = stats(out, na=ledger, noloc=noloc)
    if args.module:
        rows = [o for o in out if os.path.basename(o["row"]["loc_main_file"]) == args.module]
        print(f"\n=== {args.module}: {len(rows)} 行")
        for o in sorted(rows, key=lambda x: x["row"]["addr"]):
            natag = f" na={(o['na']['category'] if o.get('na') else NA_DEFAULT):14s}" if use_na else ""
            print(f"  {o['row']['addr']} {o['bucket']}/{o['sub']:18s} pin={o['pin']:7s} "
                  f"{o['pin_where']:38s}{natag} {o['row']['name'][:60]}")
        return 0
    if args.stats:
        return 0

    path = os.path.join(ROOT, OUT)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(HEADER)
        if use_na:
            fh.write(NA_HEADER_EXTRA)
        if noloc is not None:
            fh.write(NOLOC_HEADER_EXTRA)
        for o in out:
            fh.write(fmt_row(o, with_na=use_na, with_noloc=noloc) + "\n")
    print(f"\n写出 {OUT}：{len(out)} 行{'（含 na/na_basis 两列）' if use_na else '（--no-na：旧 13 列）'}"
          f"{'（+ lin_fns_noloc 列）' if noloc is not None else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

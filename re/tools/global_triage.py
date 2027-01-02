#!/usr/bin/env python3
"""全局缺口总清算：把 **13,263 个 `.text` 可分析函数**逐条分类（度量口径审计，只审计不改码）。

## 为什么有这个工具

`fixtures/function_coverage.tsv` 的分母 **527** 是「能按 `panic::Location`（`src/*.rs`）硬归属到
某个原版源文件的函数数」——`tools/function_coverage.py` 的文件头自己写明这是
**「可度量下限，不是模块规模」**。而 `docs/02` §12 的 **13,263** 是 Ghidra 侧 `.text` 内
全部可分析函数。两者差 12,736 条，**从来没有人逐条说过这 12,736 条是什么**。

T82（`docs/06-verification.md` (6-129)）给了 F3 的 153 条的判据（`na:std-mono` / `na:gdext-glue` /
`na:other` / `real-missing` / `unknown`），但只覆盖 F3。本工具把同一套类别名扩到**全部 13,263 条**，
用**可复算的硬证据**判，产出 `fixtures/global_triage.tsv`。

## 判据（预注册见 `fixtures/global_triage_plan.txt`，先于本脚本提交）

**第一层 = 硬归属（`panic::Location`，机械可复算）**：`.data.rel.ro` 里
`{file:&'static str, len:u64, line:u32, col:u32}` 结构，`.rela.dyn` 的
`R_X86_64_RELATIVE` 还原指针。T82 只接受 `src/` 前缀（⇒ 527 条），本工具**接受一切文件路径**：

| file 前缀/形态 | 归属 | 类 |
|---|---|---|
| `src/<name>.rs` | 本 crate（游戏 + 少数 remap 进来的三方） | 交给 527 台账 / `na:other` 细分 |
| `/rustc/<hex>/library/{core,alloc,std,…}/…` | **Rust 标准库** | `na:std-mono` |
| `…/.cargo/registry/src/…/<crate>-<ver>/…` | **第三方 crate** | `godot*`/`gdext*` ⇒ `na:gdext-glue`；其余 ⇒ `na:other` |

**第二层 = 结构证据（只对 ≤ 体积上限的函数生效；上限来自 T82 §129.3 的实测）**：
`G1` `lock cmpxchg` 写可写全局 + 零直接调用点；`G1b` 零调用点 + 地址在 `.rela.dyn` 数据表 + `0x78` 步长；
`G2` `RefCell` 借用惯用法 `[r+0x10] 0→-1` + `SLOT≥1`；`G3` 唯一调用者不引用任何 Location；
`A/B/C` std 排序单态化（三段自递归 + 元素步长 / `ucomisd`+`jp` 比较器 + 整块搬运或 `cmov`）。

**第三层 = 字符串族证据**：引用了 `res://` / Godot 引擎词汇 / 游戏业务词表 ⇒ 游戏侧；
只有 std panic 模板串 ⇒ 弱证据（不单独定案）。

**判不了就是 `unknown`**：证据不足不硬猜（AGENTS.md §3）。

## 用法

    PY=$WT/.reference/venv/bin/python
    $PY tools/global_triage.py --build-index       # 全 .text 反汇编 + 特征索引（约 1 分钟，缓存到 .agent-work）
    $PY tools/global_triage.py --control           # 正/负对照（T82 的 F3 裁决 + T71 的 31 条）
    $PY tools/global_triage.py                     # 全量：写 fixtures/global_triage.tsv + 打印统计
    $PY tools/global_triage.py --android-census    # 兄弟构建真名普查 + fixtures/global_triage_modules.tsv
    $PY tools/global_triage.py --denom-outside     # T105：Android 无项目行号的源码组 → fixtures/denom_outside.tsv
                                                   #   （预注册 fixtures/denom_outside_plan.txt；C0–C5 全过才写文件）
                                                   #   --control-only 只跑对照；--no-noloc 让 --android-census 输出与 T105 之前逐字节相同
    # T137 新增（预注册 fixtures/denom_refresh2_plan.txt）：分母外台账的**只读新鲜度闸**
    $PY tools/global_triage.py --denom-outside --check-ledger
                                                   #   重算 → 与已入库 fixtures/denom_outside.tsv 逐字节比；
                                                   #   一致 rc=0，过期 rc=2 并**逐行点名**（verdict/ours_src/note）。
                                                   #   **不写任何文件**、幂等（连跑两次 stdout 相同），实测 ~10.6–10.9 s。
                                                   #   已接进 tools/merge_check.py 的四件套（③ denomout）：
                                                   #   台账是生成物，改了分母外实现的分支必须在自己分支重跑。
    $PY tools/global_triage.py --dump 0x4600e0 ... # 单条取证（人工复核用）
    $PY tools/global_triage.py --sample 20         # 预注册抽样（人工复核用）

    # T96 新增（预注册 fixtures/global_triage_refresh_plan.txt）：
    $PY tools/global_triage.py --no-manual --out BASE.tsv   # 不含 T93 人工裁决的基线（不写 fixtures）
    $PY tools/global_triage.py --no-entries --out PRE.tsv  # 不含直接调用证据和 FDE 归并
    $PY tools/global_triage.py --self-check --baseline BASE.tsv --entries-baseline PRE.tsv  # S1–S4
    $PY tools/global_triage.py --write-diff OLD.tsv          # 逐行改判台账 fixtures/global_triage_refresh_diff.tsv

`fixtures/global_triage_entries.tsv` 在 L4/L5 完成后核对原版调用、FDE、跨构建符号及源码位置。
`T93_MANUAL_NA`（49 行 → `na:other`）最后应用。
它的地址集合每次运行都与 `fixtures/gap_modcontainer.tsv` 交叉校验（多一条/少一条直接退出）。

地址一律 **ELF vaddr（RVA）**。本工具**不改**任何既有计分工具。
"""

from __future__ import annotations

import argparse
import bisect
import collections
import contextlib
import hashlib
import io
import json
import os
import pickle
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(ROOT)
sys.path.insert(0, HERE)

import addr_probe as ap  # noqa: E402
from pathlib import Path  # noqa: E402
from ref_paths import resolve_reference_dir  # noqa: E402

REF_DIR = str(resolve_reference_dir(Path(REPO_ROOT)))
import retain_sites  # noqa: E402
import fde_review  # noqa: E402
import cyclic_sites  # noqa: E402
import contact_sites  # noqa: E402
import turn_sites  # noqa: E402
import turn_lists  # noqa: E402
import value_sites  # noqa: E402
import grid_sites  # noqa: E402
import time_probe_sites  # noqa: E402
import function_collectors  # noqa: E402
import mutation_sites  # noqa: E402
import target_collectors  # noqa: E402
import line_collector  # noqa: E402
import server_table_sites  # noqa: E402
import ban_sites  # noqa: E402
import media_drop_sites  # noqa: E402
import classdb_sites  # noqa: E402
import diagnostic_sites  # noqa: E402
import enum_codec_sites  # noqa: E402
import startup_sites  # noqa: E402
import level_shims  # noqa: E402
import parser_sites  # noqa: E402
from capstone import Cs, CS_ARCH_X86, CS_MODE_64  # noqa: E402
from capstone.x86 import (  # noqa: E402
    X86_OP_IMM, X86_OP_MEM, X86_REG_RIP,
)

OUT = os.path.join(ROOT, "fixtures", "global_triage.tsv")
OUT_SAMPLE = os.path.join(ROOT, "fixtures", "global_triage_sampling.tsv")
WORK = os.path.join(REPO_ROOT, ".agent-work", "metric-total")
INDEX_PKL = os.path.join(WORK, "text_index.pkl")
INDEX_CACHE_VERSION = 3   # A3: trimmed FDE/no-FDE code units + exact target/caller/self attribution + direct/indirect/legacy call stats
BOUNDARY = os.path.join(ROOT, "fixtures", "boundary_audit.tsv")
F3TSV = os.path.join(ROOT, "fixtures", "f3_triage.tsv")
COV = os.path.join(ROOT, "fixtures", "function_coverage.tsv")
FULL_NA = os.path.join(ROOT, "fixtures", "na_ledger_full.tsv")
ENTRIES = os.path.join(ROOT, "fixtures", "global_triage_entries.tsv")
QUERIES = os.path.join(ROOT, "fixtures", "owner_queries.tsv")
REPLAY_CALLBACK = os.path.join(ROOT, "fixtures", "replay_callback.tsv")
WEAK_CALLBACKS = os.path.join(ROOT, "fixtures", "weak_callbacks.tsv")
SUBSCRIBERS = os.path.join(ROOT, "fixtures", "subscriber_slots.tsv")

# ---------------------------------------------------------------------------
# 预注册常量（写死；改这里必须同时改 fixtures/global_triage_plan.txt）
# ---------------------------------------------------------------------------
VOL_CAP = 0x721           # T82 §129.3：na 结构规则在 >0x721 字节的函数上是假阳性
RUSTC_RE = re.compile(rb"/rustc/[0-9a-f]{8,}/library/([a-z_]+)/")
REGISTRY_RE = re.compile(rb"/\.cargo/registry/src/[^/]+/([A-Za-z0-9_.\-]+)/")
# gdext 在这份构建里是 **git checkout**（不是 crates.io）：`/.cargo/git/checkouts/gdext-<hash>/<rev>/godot-core/…`
GIT_RE = re.compile(rb"/\.cargo/git/checkouts/[^/]+/[0-9a-f]+/([A-Za-z0-9_.\-]+)/")
BUILD_RE = re.compile(rb"/build/([A-Za-z0-9_.\-]+)/out/")
# std 自己内嵌的三方（`/rust/deps/miniz_oxide-0.8.9/src/…`）⇒ 属标准库构建
RUSTDEPS_RE = re.compile(rb"/rust/deps/([A-Za-z0-9_.\-]+)/")
GODEXT_CRATE = re.compile(r"^(godot|gdext|godot4|godot-core|godot-ffi|godot-macros|godot-cell)")
# `#[derive(Serialize/Deserialize)]` 的宏产物特征串
DERIVE_RE = re.compile(r"struct [A-Za-z0-9_]+ with \d+ element|"
                       r"struct [A-Z][A-Za-z0-9_]*(Event|Info|Request|Reply|Message|Data|Params)"
                       r"(?![a-z])|"
                       r"missing field|unknown field|invalid type|invalid length|"
                       r"duplicate field|deserialize_struct|serialize_struct|"
                       r"^a sequence$|^a map$|^struct variant|"
                       r"__Field|__Visitor|Expected::|EndOfLine|LineCol")

# ---------------------------------------------------------------------------
# 类别
# ---------------------------------------------------------------------------
CLS_IMPL = "implemented"          # F1/F2，或另列的已核对入口。子类分开计数。
CLS_REAL = "real-missing"
CLS_STD = "na:std-mono"
CLS_GDX = "na:gdext-glue"
CLS_OTHER = "na:other"
CLS_UNK = "unknown"
CLASSES = [CLS_IMPL, CLS_REAL, CLS_STD, CLS_GDX, CLS_OTHER, CLS_UNK]

# ---------------------------------------------------------------------------
# 三层证据：Location 归属
# ---------------------------------------------------------------------------
_LOC_CACHE = {}


def any_location(ctx, slot):
    """`{file:&'static str, len:u64, line:u32, col:u32}`；**任何**文件路径都接受。

    与 `addr_probe.maybe_location` 的唯一区别：不要求 `src/` 前缀。
    返回 (file, line, col) 或 None。
    """
    if slot in _LOC_CACHE:
        return _LOC_CACHE[slot]
    out = None
    for d in (0, -8, -16):
        s = slot + d
        if s not in ctx.rel:
            continue
        p = ctx.rel[s]
        try:
            ln = struct.unpack("<Q", ctx.read(s + 8, 8))[0]
            line, col = struct.unpack("<II", ctx.read(s + 16, 8))
        except Exception:
            continue
        if not (0 < ln <= 300):
            continue
        raw = ctx.read(p, ln) or b""
        if len(raw) != ln or not all(0x20 <= c < 0x7F for c in raw):
            continue
        txt = raw.decode("ascii")
        if not (txt.endswith(".rs") or ".rs:" in txt or "/src/" in txt):
            continue
        if not (0 < line < 400000 and 0 < col < 4000):
            continue
        out = (txt, line, col)
        break
    _LOC_CACHE[slot] = out
    return out


def file_family(f):
    """文件路径 → (family, detail)。family ∈ {crate, std, gdext, registry, other}"""
    b = f.encode()
    if f.startswith("src/"):
        return "crate", f
    m = RUSTC_RE.search(b)
    if m:
        return "std", m.group(1).decode()
    m = RUSTDEPS_RE.search(b)                      # std 内嵌三方 ⇒ 也算标准库构建
    if m:
        return "std", "deps:" + m.group(1).decode()
    if "/gdext-" in f or "/godot-core/" in f or "/godot-ffi/" in f or "/godot-cell/" in f:
        return "gdext", f
    m = GIT_RE.search(b)
    if m:
        crate = m.group(1).decode()
        return ("gdext" if GODEXT_CRATE.match(crate) else "registry"), crate
    m = BUILD_RE.search(b)
    if m:
        crate = m.group(1).decode()
        return ("gdext" if GODEXT_CRATE.match(crate) else "registry"), "build:" + crate
    m = REGISTRY_RE.search(b)
    if m:
        crate = m.group(1).decode()
        return ("gdext" if GODEXT_CRATE.match(crate) else "registry"), crate
    if "/library/" in f:
        return "std", "?"
    return "other", f


# ---------------------------------------------------------------------------
# 第一层：全 .text 索引（per-funcstart 特征 + 引用解析）
# ---------------------------------------------------------------------------
def _exec_ranges(ctx):
    return [(a, b) for a, b in ctx.exec_ranges if b - a > 4096]


def _sec_of(ctx, va):
    for s in ctx.elf.secs:
        if s["size"] and (s["flags"] & 0x2) and s["addr"] <= va < s["addr"] + s["size"]:
            return s["name"]
    return None


def _in_exec(ctx, va):
    for a, b in ctx.exec_ranges:
        if a <= va < b:
            return True
    return False


def resolve_target(ctx, t, strcache):
    """rip 相对目标的类型与内容。返回 (kind, payload)。"""
    if t in strcache:
        return strcache[t]
    if _in_exec(ctx, t):
        out = ("code", None)
        strcache[t] = out
        return out
    loc = any_location(ctx, t)
    if loc:
        out = ("loc", loc[0])          # 只存**文件路径**；族由 classify 现算（改判据不必重建索引）
        strcache[t] = out
        return out
    # 重定位槽里的裸指针 → 代码指针 / 字符串 / 数据
    if t in ctx.rel:
        p = ctx.rel[t]
        if _in_exec(ctx, p):
            out = ("code", None)      # 函数指针表 / vtable 槽 ⇒ 也是 gdext 派的强特征
            strcache[t] = out
            return out
        raw = ctx.cstr(p, 160)
        if len(raw) >= 4 and all(0x20 <= c < 0x7F for c in raw):
            out = ("str", raw.decode("ascii"))
            strcache[t] = out
            return out
        out = ("slot", None)
        strcache[t] = out
        return out
    raw = ctx.cstr(t, 160)
    if len(raw) >= 4 and all(0x20 <= c < 0x7F for c in raw):
        out = ("str", raw.decode("ascii"))
    else:
        out = ("data", None)
    strcache[t] = out
    return out


def _index_cache_key(ctx, starts):
    return "v%d:%s:%d:%d:%s" % (
        INDEX_CACHE_VERSION,
        os.path.abspath(ctx.so),
        os.path.getsize(ctx.so),
        os.stat(ctx.so).st_mtime_ns,
        hashlib.sha256(b",".join(b"%x" % s for s in starts)).hexdigest()[:16],
    )


def _trim_no_fde_end(ctx, lo, hi, md=None):
    """Trim trailing `int3` alignment padding from a no-FDE `.text` range `[lo, hi)`."""
    blob = ctx.read(lo, hi - lo)
    if not blob:
        return hi
    if md is None:
        md = Cs(CS_ARCH_X86, CS_MODE_64)
    insns = list(md.disasm(blob, lo))
    if not insns:
        return hi
    # Preserve full range if Capstone stopped before hi (unexpected non-decodable bytes).
    if insns[-1].address + insns[-1].size != hi:
        return hi
    while len(insns) > 1 and insns[-1].mnemonic == "int3":
        insns.pop()
    return insns[-1].address + insns[-1].size


def _build_no_fde_ranges(ctx, starts):
    """Build sorted non-overlapping `(lo, hi)` extents for `.text` Ghidra starts without an FDE."""
    tsec = ctx.elf.sec(".text")
    t_hi = (tsec["addr"] + tsec["size"]) if tsec else 0
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    out = []
    for s in starts:
        if ctx.fde_extent(s) is None:
            idx = bisect.bisect_right(starts, s)
            nxt_s = starts[idx] if idx < len(starts) else t_hi
            fi = bisect.bisect_right(ctx.fde_lo, s)
            nxt_f = ctx.fde_lo[fi] if fi < len(ctx.fde_lo) else t_hi
            end = min(nxt_s, nxt_f, t_hi) if t_hi else min(nxt_s, nxt_f)
            if end > s:
                end = _trim_no_fde_end(ctx, s, end, md)
                out.append((s, end))
    out.sort()
    return out


def _find_no_fde_extent(ctx, starts_set, tgt, no_fde_ranges=None):
    """Return `(lo, hi)` if `tgt` lies inside a no-FDE `.text` code unit, else None."""
    if no_fde_ranges is not None:
        idx = bisect.bisect_right(no_fde_ranges, (tgt, 1 << 64)) - 1
        if 0 <= idx < len(no_fde_ranges):
            lo, hi = no_fde_ranges[idx]
            if lo <= tgt < hi:
                return (lo, hi)
        return None
    prev_s = max((s for s in starts_set if s <= tgt), default=None)
    if prev_s is None or ctx.fde_extent(prev_s) is not None:
        return None
    tsec = ctx.elf.sec(".text")
    t_hi = (tsec["addr"] + tsec["size"]) if tsec else 0
    nxt_s = min((s for s in starts_set if s > prev_s), default=t_hi)
    fi = bisect.bisect_right(ctx.fde_lo, prev_s)
    nxt_f = ctx.fde_lo[fi] if fi < len(ctx.fde_lo) else t_hi
    end = min(nxt_s, nxt_f, t_hi) if t_hi else min(nxt_s, nxt_f)
    if end <= prev_s:
        return None
    end = _trim_no_fde_end(ctx, prev_s, end)
    return (prev_s, end) if prev_s <= tgt < end else None


def _unit_has_insn(ctx, lo, hi, tgt):
    """Return True iff `tgt` is an exact instruction boundary inside `[lo, hi)`."""
    blob = ctx.read(lo, hi - lo)
    if not blob:
        return False
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    for ins in md.disasm(blob, lo):
        if ins.address == tgt:
            return True
        if ins.address > tgt:
            return False
    return False


def _build_code_units(ctx, starts):
    """Build sorted non-overlapping executable code units: all executable FDEs + no-FDE .text starts."""
    units = []
    for lo, ln in ctx.fde_ranges:
        sec = _sec_of(ctx, lo)
        if sec is not None and _in_exec(ctx, lo):
            units.append((lo, lo + ln, sec, "fde"))
    for lo, hi in _build_no_fde_ranges(ctx, starts):
        units.append((lo, hi, _sec_of(ctx, lo) or ".text", "no_fde"))
    units.sort()
    return units


def resolve_call_target(ctx, starts_set, tgt, valid_insns=None, no_fde_ranges=None):
    """Resolve a call/GOT target VA to `(owner_start_or_None, kind, section_name)`.

    Never clamps out-of-range, cross-section, function-gap, missing-FDE, or
    mid-instruction targets onto a preceding Ghidra funcstart.
    """
    sec = _sec_of(ctx, tgt)
    if sec in (".plt", ".plt.sec", ".plt.got"):
        return None, "plt", sec
    if sec is None:
        return None, "unmapped", None
    if sec != ".text":
        return None, "cross_section", sec
    ex = ctx.fde_extent(tgt)
    if tgt in starts_set:
        if ex is not None and ex[0] == tgt:
            return tgt, "exact_fde_start", sec
        if ex is None:
            if valid_insns is None or tgt in valid_insns:
                return tgt, "exact_no_fde_start", sec
            return None, "mid_insn_target", sec
        # Inside an enclosing FDE: accept genuine multi-entry instruction boundaries,
        # reject mid-instruction Ghidra splits (verified on-demand if valid_insns is omitted).
        is_valid = (tgt in valid_insns) if valid_insns is not None else _unit_has_insn(ctx, ex[0], ex[1], tgt)
        if is_valid:
            return tgt, "fde_interior_entry", sec
        return None, "mid_insn_target", sec
    if ex is not None and ex[0] == tgt:
        return None, "missing_fde_start", sec
    if ex is not None and ex[0] < tgt < ex[1]:
        is_valid = (tgt in valid_insns) if valid_insns is not None else _unit_has_insn(ctx, ex[0], ex[1], tgt)
        if not is_valid:
            return None, "mid_insn_target", sec
        if ex[0] in starts_set:
            return ex[0], "fde_interior_parent", sec
        return None, "missing_fde_interior", sec
    nf = _find_no_fde_extent(ctx, starts_set, tgt, no_fde_ranges)
    if nf is not None and nf[0] < tgt < nf[1]:
        is_valid = (tgt in valid_insns) if valid_insns is not None else _unit_has_insn(ctx, nf[0], nf[1], tgt)
        if not is_valid:
            return None, "mid_insn_target", sec
        return nf[0], "no_fde_interior_parent", sec
    return None, "text_gap", sec


def build_index(verbose=True, cache_path=None):
    ctx = ap.Ctx(ap.SO_DEFAULT)
    p = os.environ.get("GW2_FUNCSTARTS") or _find_funcstarts()
    with open(p, "rb") as stream:
        raw = pickle.load(stream)
    starts = sorted(int(x, 16) if isinstance(x, str) else int(x) for x in raw)
    pkl_path = cache_path or os.environ.get("GW2_INDEX_CACHE") or INDEX_PKL
    key = _index_cache_key(ctx, starts)
    if os.path.exists(pkl_path):
        try:
            with open(pkl_path, "rb") as stream:
                k, data = pickle.load(stream)
            if (k == key and isinstance(data, dict)
                    and data.get("cache_version") == INDEX_CACHE_VERSION):
                if verbose:
                    print("index cache 命中（v%d）：%s" % (INDEX_CACHE_VERSION, pkl_path))
                return ctx, starts, data
        except Exception:
            pass
    os.makedirs(os.path.dirname(os.path.abspath(pkl_path)), exist_ok=True)
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    strcache = {}
    funcs = {}
    starts_set = set(starts)
    fde_set = set(ctx.fde_lo)
    tsec = ctx.elf.sec(".text")
    text_hi = (tsec["addr"] + tsec["size"]) if tsec else 0
    t0 = __import__("time").time()

    # Pass 1: disassemble true executable code units (all executable FDEs + trimmed no-FDE .text starts)
    # so direct/indirect call statistics and self-call counts use exact ELF boundaries with zero
    # mid-instruction corruption or swallowed-FDE leakage.
    units = _build_code_units(ctx, starts)
    no_fde_ranges = [(u_lo, u_hi) for u_lo, u_hi, _u_sec, u_kind in units if u_kind == "no_fde"]
    valid_insn_unit = {}  # exact instruction VA -> enclosing code unit start u_lo
    unit_direct = []      # (u_lo, pc, tgt)
    unit_indirect = []    # (u_lo, pc, slot, tgt, mnem)
    for u_lo, u_hi, _u_sec, _u_kind in units:
        blob = ctx.read(u_lo, u_hi - u_lo)
        if not blob:
            continue
        for ins in md.disasm(blob, u_lo):
            valid_insn_unit[ins.address] = u_lo
            m = ins.mnemonic
            ops = ins.operands
            if m == "call" and ops and ops[0].type == X86_OP_IMM:
                unit_direct.append((u_lo, ins.address, ops[0].imm & 0xFFFFFFFFFFFFFFFF))
            elif (m in ("call", "jmp") and len(ops) == 1
                  and ops[0].type == X86_OP_MEM and ops[0].mem.base == X86_REG_RIP):
                slot = ins.address + ins.size + ops[0].mem.disp
                if slot in ctx.rel:
                    unit_indirect.append((u_lo, ins.address, slot, ctx.rel[slot], m))

    # Pass 2: per-Ghidra-funcstart feature extraction (L1/L2/L3 non-call features) plus exact
    # legacy bisect_right direct-call traceability (target, caller, and self-call anomalies).
    legacy_callers = collections.defaultdict(list)
    legacy_external_pcs = collections.defaultdict(set)
    legacy_clamped = collections.defaultdict(collections.Counter)
    legacy_wrong_caller = collections.Counter()
    legacy_self_anomalies = []
    legacy_direct_pcs = set()
    for i, s in enumerate(starts):
        nxt = starts[i + 1] if i + 1 < len(starts) else (text_hi if s < text_hi else s + 16)
        ex = ctx.fde_extent(s)
        size_fde = (ex[1] - ex[0]) if (ex and s in fde_set) else 0
        blob = ctx.read(s, nxt - s)
        f = dict(size=nxt - s, size_fde=size_fde, n_insn=0, self_calls=0, strides=[],
                 ucomisd=0, jp=0, bulk=0, cmov=0, atomics=[], borrow=[],
                 n_direct_call=0, n_plt=0, callees=[],
                 n_indirect_call=0, indirect_callees=[], rips=[], ret_like=False)
        rips = []
        for ins in md.disasm(blob, s):
            f["n_insn"] += 1
            m = ins.mnemonic
            ops = ins.operands
            if m == "call" and ops and ops[0].type == X86_OP_IMM:
                tgt = ops[0].imm & 0xFFFFFFFFFFFFFFFF
                legacy_direct_pcs.add((ins.address, tgt))
                ti = bisect.bisect_right(starts, tgt) - 1
                legacy_owner = starts[ti] if ti >= 0 else None
                true_caller = valid_insn_unit.get(ins.address)
                res_owner, res_kind, res_sec = resolve_call_target(
                    ctx, starts_set, tgt, valid_insn_unit, no_fde_ranges
                )
                if legacy_owner == s:
                    if true_caller is None:
                        reason = "unmapped_mid_insn" if res_sec is None else "mid_insn_bogus_call"
                        legacy_self_anomalies.append((s, ins.address, tgt, reason))
                    elif res_owner != s:
                        reason = "swallowed_fde_self_call" if tgt == true_caller else res_kind
                        legacy_self_anomalies.append((s, ins.address, tgt, reason))
                    elif true_caller != s:
                        legacy_self_anomalies.append((s, ins.address, tgt, "swallowed_fde_calling_host"))
                elif legacy_owner is not None:
                    legacy_callers[legacy_owner].append(s)
                    legacy_external_pcs[legacy_owner].add(ins.address)
                    if true_caller is None:
                        reason = "unmapped_mid_insn" if res_sec is None else "mid_insn_bogus_call"
                        legacy_clamped[legacy_owner][reason] += 1
                    elif res_owner != legacy_owner:
                        reason = ("cross_section:%s" % res_sec) if res_kind == "cross_section" else res_kind
                        legacy_clamped[legacy_owner][reason] += 1
                    elif true_caller == res_owner:
                        legacy_clamped[legacy_owner]["internal_split_self_call"] += 1
                    elif true_caller != s:
                        reason = "internal_split_caller" if true_caller in starts_set else "swallowed_fde_caller"
                        legacy_wrong_caller[reason] += 1
            if m in ("imul", "mul") and len(ops) == 3 and ops[2].type == X86_OP_IMM:
                v = ops[2].imm
                if 0x20 <= v <= 0x10000:
                    f["strides"].append(v)
            if m.startswith("ucomis") or m in ("comisd", "comiss"):
                f["ucomisd"] += 1
            if m in ("jp", "jpe", "jnp", "jpo"):
                f["jp"] += 1
            if m in ("movups", "movaps", "movdqu", "movdqa"):
                f["bulk"] += 1
            if m.startswith("cmov"):
                f["cmov"] += 1
            if m.endswith("cmpxchg") and 240 in (getattr(ins, "prefix", None) or ()):
                for op in ops:
                    if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                        t = ins.address + ins.size + op.mem.disp
                        if _sec_of(ctx, t) in (".data", ".bss", ".got", ".data.rel.ro") \
                                and t not in f["atomics"]:
                            f["atomics"].append(t)
            if m == "mov" and len(ops) == 2 and ops[0].type == X86_OP_MEM \
                    and ops[1].type == X86_OP_IMM:
                if ops[1].imm & 0xFFFFFFFFFFFFFFFF == 0xFFFFFFFFFFFFFFFF \
                        and ops[0].mem.disp == 0x10:
                    f["borrow"].append(ins.address)
            for op in ops:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    rips.append(ins.address + ins.size + op.mem.disp)
        f["rips"] = rips
        f["ret_like"] = bool(f["n_insn"] <= 3 and blob)
        funcs[s] = f

    # Populate accurate direct & indirect call statistics from Pass 1 (true code units).
    # `callers[owner]` records every direct call site's caller function (length = direct call sites;
    # `direct_caller_fns[owner]` = sorted distinct direct caller functions).
    callers = collections.defaultdict(list)
    direct_call_sites = collections.defaultdict(list)
    indirect_call_sites = collections.defaultdict(list)
    direct_target_kinds = collections.Counter()
    indirect_target_kinds = collections.Counter()
    legacy_recovered_external = collections.Counter()
    true_direct_pcs = set()
    direct_self_calls = 0
    indirect_self_calls = 0

    for u_lo, pc, tgt in unit_direct:
        true_direct_pcs.add((pc, tgt))
        owner, kind, _tgt_sec = resolve_call_target(
            ctx, starts_set, tgt, valid_insn_unit, no_fde_ranges
        )
        direct_target_kinds[kind] += 1
        if u_lo in funcs:
            funcs[u_lo]["n_direct_call"] += 1
            if kind == "plt":
                funcs[u_lo]["n_plt"] += 1
        if owner == u_lo:
            direct_self_calls += 1
            if u_lo in funcs:
                funcs[u_lo]["self_calls"] += 1
        elif owner is not None:
            callers[owner].append(u_lo)
            direct_call_sites[owner].append((u_lo, pc))
            if u_lo in funcs:
                funcs[u_lo]["callees"].append(owner)
            if pc not in legacy_external_pcs[owner]:
                pc_sec = _sec_of(ctx, pc)
                if pc_sec != ".text":
                    legacy_recovered_external["cross_section_caller:%s" % pc_sec] += 1
                else:
                    ti = bisect.bisect_right(starts, pc) - 1
                    host_s = starts[ti] if ti >= 0 else None
                    if host_s == owner:
                        legacy_recovered_external["swallowed_fde_calling_host"] += 1
                    else:
                        legacy_recovered_external["sliced_by_mid_insn_split"] += 1

    for u_lo, pc, slot, tgt, mnem in unit_indirect:
        owner, kind, _tgt_sec = resolve_call_target(
            ctx, starts_set, tgt, valid_insn_unit, no_fde_ranges
        )
        indirect_target_kinds[kind] += 1
        if u_lo in funcs:
            funcs[u_lo]["n_indirect_call"] += 1
        if owner == u_lo:
            indirect_self_calls += 1
        elif owner is not None:
            indirect_call_sites[owner].append((u_lo, pc, slot, mnem))
            if u_lo in funcs:
                funcs[u_lo]["indirect_callees"].append(owner)

    direct_caller_fns = {k: sorted(set(v)) for k, v in callers.items()}
    indirect_caller_fns = {
        k: sorted({c for c, _pc, _sl, _m in v})
        for k, v in indirect_call_sites.items()
    }
    legacy_clamped_dict = {k: dict(sorted(v.items())) for k, v in sorted(legacy_clamped.items())}
    legacy_self_kinds = collections.Counter(reason for _s, _pc, _tgt, reason in legacy_self_anomalies)
    call_target_summary = dict(
        direct=dict(sorted(direct_target_kinds.items())),
        direct_self_calls=direct_self_calls,
        indirect=dict(sorted(indirect_target_kinds.items())),
        indirect_self_calls=indirect_self_calls,
        legacy_misattributed_total=sum(sum(v.values()) for v in legacy_clamped.values()),
        legacy_misattributed_owners=len(legacy_clamped),
        legacy_wrong_caller_sites=dict(sorted(legacy_wrong_caller.items())),
        legacy_self_call_anomalies=len(legacy_self_anomalies),
        legacy_self_call_anomaly_kinds=dict(sorted(legacy_self_kinds.items())),
        legacy_recovered_external_sites=dict(sorted(legacy_recovered_external.items())),
        legacy_bogus_mid_insn_calls=len(legacy_direct_pcs - true_direct_pcs),
        legacy_missed_real_calls=len(true_direct_pcs - legacy_direct_pcs),
    )

    # 引用解析
    for s, f in funcs.items():
        for t in f["rips"]:
            if t not in strcache:
                resolve_target(ctx, t, strcache)
        f["rips"] = sorted(set(f["rips"]))
    data = dict(
        cache_version=INDEX_CACHE_VERSION,
        funcs=funcs,
        callers=dict(callers),
        direct_call_sites=dict(direct_call_sites),
        direct_caller_fns=direct_caller_fns,
        indirect_call_sites=dict(indirect_call_sites),
        indirect_caller_fns=indirect_caller_fns,
        legacy_callers=dict(legacy_callers),
        legacy_clamped_breakdown=legacy_clamped_dict,
        legacy_self_call_anomalies=legacy_self_anomalies,
        call_target_summary=call_target_summary,
        targets=strcache,
    )
    tmp_pkl = "%s.tmp.%d" % (pkl_path, os.getpid())
    try:
        with open(tmp_pkl, "wb") as stream:
            pickle.dump((key, data), stream)
        os.replace(tmp_pkl, pkl_path)
    except Exception:
        try:
            if os.path.exists(tmp_pkl):
                os.unlink(tmp_pkl)
        except OSError:
            pass
        raise
    if verbose:
        print("index 建好（v%d）：%d funcs，%d code units，%d 个 rip 目标，%.1fs → %s"
              % (INDEX_CACHE_VERSION, len(funcs), len(units), len(strcache),
                 __import__("time").time() - t0, pkl_path))
    return ctx, starts, data


def _find_funcstarts():
    forced = os.environ.get("GW2_FUNCSTARTS")
    if forced and os.path.exists(forced):
        return forced
    ref_cand = os.path.join(REF_DIR, "upstream", "analysis", "funcstarts_ghidra_va.pkl")
    if os.path.exists(ref_cand):
        return ref_cand
    d = ROOT
    for _ in range(6):
        c = os.path.join(d, ".reference", "upstream", "analysis", "funcstarts_ghidra_va.pkl")
        if os.path.exists(c):
            return c
        c = os.path.join(d, "analysis", "funcstarts_ghidra_va.pkl")
        if os.path.exists(c):
            return c
        d = os.path.dirname(d)
    raise SystemExit("找不到 funcstarts_ghidra_va.pkl（设 GW2_FUNCSTARTS）")


# ---------------------------------------------------------------------------
# 台账读取
# ---------------------------------------------------------------------------
def read_tsv(path, need_hex_first=True):
    rows = []
    hdr = None
    with open(path, encoding="utf-8") as fh:
        for ln in fh:
            if ln.startswith("#") or not ln.strip():
                continue
            p = ln.rstrip("\n").split("\t")
            if hdr is None:
                hdr = p
                continue
            if need_hex_first and not p[0].startswith("0x"):
                continue
            rows.append(dict(zip(hdr, p)))
    return rows


def read_boundary():
    return {int(r["addr"], 16): r for r in read_tsv(BOUNDARY)}


def read_cov():
    """`fixtures/function_coverage.tsv` **没有表头行**（列名写在文件头注释里）⇒ 位置解析。"""
    out = []
    cols = ["addr", "name", "name_src", "module", "ours", "ours_loc", "bucket",
            "sub", "pin", "type_check", "verdict", "why", "missing",
            "na_category", "na_evidence", "lin_fns_noloc"]
    authority = read_tsv(FULL_NA, False)
    expected = {r["vaddr"]: r["category"] for r in authority}
    if len(authority) != 527 or len(expected) != len(authority):
        raise ValueError("na_ledger_full.tsv 须有 527 个唯一地址")
    with open(COV, encoding="utf-8") as fh:
        for ln in fh:
            if ln.startswith("#") or not ln.strip():
                continue
            p = ln.rstrip("\n").split("\t")
            if not p[0].startswith("0x") or len(p) != len(cols):
                raise ValueError("function_coverage.tsv 列数或地址错误 %s" % p[0])
            d = dict(zip(cols, p))
            d["addr"] = d["addr"].split(".")[0]
            a = d["addr"]
            if a not in expected or d.get("na_category") != expected.pop(a):
                raise ValueError("%s 重复、缺失或与 na_ledger_full.tsv 不符" % a)
            out.append(d)
    if expected:
        raise ValueError("function_coverage.tsv 缺地址 %s" % sorted(expected)[:5])
    return out


def ledger_label(row):
    """全 527 台账优先。T82 只保留作历史控制，不向现在的类别回填。"""
    if row["bucket"] in ("F1", "F2"):
        return CLS_IMPL, row["bucket"]
    category = row["na_category"]
    if row["bucket"] != "F3":
        raise ValueError("未覆盖的档位 %s/%s" % (row["addr"], row["bucket"]))
    if category == "na:ghidra-split":
        return CLS_OTHER, "dup:ghidra-split"
    if category not in (CLS_STD, CLS_OTHER, CLS_GDX, CLS_REAL, CLS_UNK):
        raise ValueError("未知排除类别 %s/%s" % (row["addr"], category))
    return category, "F3"


# ---------------------------------------------------------------------------
# 分类
# ---------------------------------------------------------------------------
# **强**游戏证据：出现即几乎不可能属于 std/三方（`res://` 资源路径、类名、场景文件）
GAME_STRONG = re.compile(r"res://|graphwar|Graphwar|\.tscn|\.tres|\.pck|"
                         r"GraphwarRootNode|GraphwarButton|EntityDrawer|EffectDrawer|"
                         r"GraphwarPlane|GraphwarLanVBox|GraphwarSetupControl", )
# **弱**游戏证据：`fire/shot/target/effect/draw_/texture/scene/rank/level_/turn_/sound/replay/lan_/bot_`
# ⚠ 抽样复核实测：`.rodata` 的串是**连续排布**的，`cstr(160)` 会把相邻串一起读出来 ⇒
#    弱词在"三方 crate 的 serde 字段名 blob"里也会命中（例 openh264 / ron / clap 的字段名）。
#    因此**弱信号不单独定案**：只降级为 `unknown / str-weak-game`（保守，仍计入缺口）。
GAME_WEAK = re.compile(r"campaign|soldier|Soldier|team_|obstacle|turn_|effect|Effect|fx_|"
                       r"sound|Sound|replay|Replay|rank|Rank|lan_|bot_|Bot|level_|"
                       r"scene|Scene|sprite|Sprite|texture|Texture|draw_|vertex|"
                       r"polygon|Polygon|fire|Fire|shot|Shot|target|Target|_event")
GDX_STRONG = re.compile(r"godot|Godot|GDExtension|gdextension|Variant|ObjectDB|ClassDB|"
                        r"ptrcall|_bind_methods|GodotClass|ExtensionLibrary|Dictionary|"
                        r"PackedVector|GString|StringName|Callable|NodePath|RefCounted|"
                        r"upcast_ref|downcast_ref|Upcast failed|null instance ID|"
                        r"validated_objectarray_to_variant|resized|init_ref\(\) failed|"
                        r"Cannot convert|godot_ffi|GDExtensionClassCreationInfo|"
                        r"globalize_path|ProjectSettings|call_deferred|Gd<|godot_core::|"
                        r"InstanceId|emit_signal|get_node|add_child|ClassDB|"
                        r"GDExtensionClass|VariantType|PropertyInfo|MethodInfo")
# 三方 crate 的词汇（只作 L3 弱证据的**细分**用；硬证据仍是 L1e 的 registry Location）
VENDOR_STRONG = [
    ("regex", re.compile(r"teddymasks|rabinkarp|RabinKarp|Onepass|backtrack|hybriddfa|"
                         r"ReverseSuffix|group_info|minimum_len|regex-automata|prefilter")),
    ("rustls/webpki/ring", re.compile(r"DHKEM_|HKDF_SHA|CertificateRevocation|revocation_date|"
                                      r"signed_data|BorrowedCertRevocationList|next_update|"
                                      r"KeyCompromise|CaCompromise|webpki|rustls|tls1[23]|"
                                      r"expand 32-byte k|chacha|poly1305|ECDH|X25519|P-256")),
    ("serde/serde_json", re.compile(r"invalid type: |missing field `|unknown variant `|"
                                    r"expected value at line|trailing characters")),
    ("http/hyper/tokio", re.compile(r"missing URI scheme|invalid HTTP version|hyper|"
                                    r"header name|StatusCode|content-length|chunked|tokio")),
    ("clap", re.compile(r"error: unexpected argument|USAGE:|--help|clap")),
    ("flate2/miniz_oxide", re.compile(r"deflate|inflate|zlib|adler|huffman")),
    ("hound", re.compile(r"wav|WAVE|sample rate|RIFF")),
    ("openh264", re.compile(r"openh264|SVC|NAL unit|h264|H\.264")),
    ("neli", re.compile(r"netlink|NETLINK|nlmsg|rtnetlink")),
    ("chrono/time", re.compile(r"chrono|timestamp|offset_from_utc|%Y-%m-%d|Parsed")),
    ("base64/percent-encoding/idna/url", re.compile(r"invalid base64|base64|percent|punycode|"
                                                    r"URL parse|relative URL")),
    ("log/tracing", re.compile(r"tracing|TRACE|DEBUG|WARN")),
]
STD_PANIC = re.compile(r"^(\/rustc\/|library\/|"
                       r"called `Option::|called `Result::|index out of bounds|"
                       r"slice index starts|range end index|attempt to |"
                       r"capacity overflow|already borrowed|assertion failed|"
                       r"misaligned pointer|unwrap|panic|invalid utf-8|"
                       r"cannot access a Thread Local|"
                       r"a formatting trait implementation)")


def struct_na(s, f, callers, size_freq):
    """第二层结构证据（T82 §129.1 的 6 条，只对 `max(size,size_fde) ≤ VOL_CAP` 生效）。

    返 dict 命中即 na，否则 None。**A/B/C 全不中 ⇒ 不判 std**（T82 预注册同纪律）。
    """
    if max(f["size"], f["size_fde"]) > VOL_CAP:
        return None
    hits = []
    A = f["self_calls"] >= 2 and bool(f["strides"])
    cmp_hit = f["ucomisd"] >= 2 and f["jp"] >= 2
    pair = size_freq.get(f["size"], 0) >= 2
    B = cmp_hit and (f["bulk"] >= 2 or f["cmov"] >= 4)
    C = cmp_hit and pair
    nc = len(callers.get(s, ()))
    if bool(f["atomics"]) and nc == 0:
        hits.append("G1")
    if nc == 0 and len(f.get("slots") or ()) >= 1 and 0x78 in f["strides"]:
        hits.append("G1b")
    if bool(f["borrow"]) and nc <= 1 and len(f.get("slots") or ()) >= 1:
        hits.append("G2")
    if hits:
        return dict(cls=CLS_GDX, sub="struct:" + "+".join(hits),
                    evid="结构证据 %s（体积 %#x ≤ 上限 %#x；调用点 %d、表槽 %d）"
                         % ("+".join(hits), max(f["size"], f["size_fde"]), VOL_CAP, nc,
                            len(f.get("slots") or ())),
                    layer="L2-struct")
    if A or B or C:
        return dict(cls=CLS_STD, sub="struct:sortmono",
                    evid="std 单态化特征 %s：自递归 %d/步长 %s/比较器 %d+%d/搬运 %d/cmov %d/尺寸成对 %s（%#x 字节）"
                         % ("A" if A else "" + "B" if B else "" + "C" if C else "",
                            f["self_calls"], ",".join("%#x" % v for v in f["strides"][:2]),
                            f["ucomisd"], f["jp"], f["bulk"], f["cmov"], pair,
                            max(f["size"], f["size_fde"])),
                    layer="L2-struct")
    return None


def classify(ctx, s, f, callers, bnd, cov, cls_index, size_freq, shared_locs,
             use_ledger=True):
    """返回 dict(cls, sub, evid, layer)。

    `use_ledger=False` ⇒ **不看 527 台账 / T82 台账**，只靠 L1–L3 的独立证据判。
    控制组的「独立」列用这个，这样 A/B 组才是真正的独立复核，而不是把 T82 的结论抄一遍。
    """
    # --- 第一层：Location 硬归属 ---
    fam_files = collections.Counter()
    fam_lines = collections.defaultdict(list)
    locs = []
    for t in f["rips"]:
        k = cls_index.get(t)
        if not k or k[0] != "loc":
            continue
        L = any_location(ctx, t)
        if not L:
            continue
        fam, det = file_family(L[0])
        locs.append((fam, L))
        fam_files[(fam, L[0])] += 1
        fam_lines[fam].append(L[1])
    fams = {fam for fam, _ in locs}
    has_crate = "crate" in fams
    if has_crate and use_ledger:
        row = cov.get(s)
        b = bnd.get(s)
        if row:
            cls, sub = ledger_label(row)
            if cls == CLS_IMPL:
                if row["why"].startswith("C-23"):
                    return dict(cls=cls, sub=sub, evid=row["why"], layer="L1-location")
                return dict(cls=cls, sub=sub,
                            evid="Location src/… 硬归属；T38 台账 %s（已实现）" % sub,
                            layer="L1-location")
            return dict(cls=cls, sub=sub, layer="L1-ledger",
                        evid="F3，na_ledger_full.tsv 核准 %s" % row["na_category"])
        # 引用 crate Location 但不在 527：**先**走 T82 的结构 na 规则（宏产物也会引用模块 Location，
        # 例 0x4e3b00 = `__register_methods` 引用 graphwar_lan_vbox.rs:54 仍判 na:gdext-glue）。
        sh = struct_na(s, f, callers, size_freq)
        if sh:
            return sh
        # 与 527 里某条**共享同一个 crate Location** ⇒ 同一源码函数被 Ghidra 切出来的另一块，
        # **不是**新的缺口（T82 §129.2 的 4 条"边界不在 .eh_frame 起点"就是这一类）。
        mine = {"%s:%d:%d" % L for fam, L in locs if fam == "crate"}
        if mine & shared_locs:
            return dict(cls=CLS_OTHER, sub="dup:ghidra-split",
                        evid="与 527 中某条共享 crate Location ⇒ 同一源码函数的另一块切分，不重复计缺口",
                        layer="L1-location")
        # 有 src/ Location 但不在 527（罕见）
        return dict(cls=CLS_REAL, sub="crate-loc-unmapped",
                    evid="引用 src/… Location 但不在 527 台账（%s）" % (b.get("loc_main_file") if b else "—"),
                    layer="L1-location")
    # --- 第一层 b：std / gdext / 三方 registry Location ---
    if "gdext" in fams:
        crates = sorted({c for fam, c in fam_files if fam == "gdext"})
        return dict(cls=CLS_GDX, sub="loc-gdext",
                    evid="gdext/godot 的 Location（git checkout 或 build 产物）⇒ %s" % ", ".join(crates[:3]),
                    layer="L1-location")
    if "registry" in fams:
        crates = sorted({c for fam, c in fam_files if fam == "registry"})
        sub = "3rd:" + ",".join(crates[:3])
        isg = any(GODEXT_CRATE.match(c) for c in crates)
        return dict(cls=CLS_GDX if isg else CLS_OTHER,
                    sub=("gdext" if isg else "third-party"),
                    evid=".cargo/registry Location ⇒ 三方 crate：%s" % ", ".join(crates[:4]),
                    layer="L1-location")
    if "std" in fams:
        mods = sorted({(m or "?").split("/")[0].split("-")[0] for fam, m in fam_files if fam == "std"})
        return dict(cls=CLS_STD, sub="std:" + ",".join(mods[:3]),
                    evid="/rustc/…/library/ 或 /rust/deps/ 的 Location ⇒ 标准库代码（%s）"
                         % ",".join(mods[:3]),
                    layer="L1-location")
    if "other" in fams:
        files = sorted({m for fam, m in fam_files if fam == "other"})
        return dict(cls=CLS_OTHER, sub="loc-other",
                    evid="非 std/非 registry 的 Location：%s" % ", ".join(files[:2]),
                    layer="L1-location")
    # --- 第二层：结构证据（体积上限内） ---
    sh = struct_na(s, f, callers, size_freq)
    if sh:
        return sh
    # --- 第三层：字符串族 ---
    strs = []
    for t in f["rips"]:
        k = cls_index.get(t)
        if k and k[0] == "str":
            strs.append(k[1])
    gdx_s = [x for x in strs if GDX_STRONG.search(x)]
    game_s = [x for x in strs if GAME_STRONG.search(x)]
    derive_s = [x for x in strs if DERIVE_RE.search(x)]
    if derive_s and not gdx_s:
        return dict(cls=CLS_OTHER, sub="derive:serde",
                    evid="`#[derive(Serialize/Deserialize)]` 宏产物特征串（%s）⇒ 源码层只需写 struct + derive"
                         % derive_s[0][:56],
                    layer="L3-str")
    if gdx_s:
        return dict(cls=CLS_GDX, sub="str-godot",
                    evid="引用 Godot 引擎/gdext 字符串（%s%s）⇒ gdext 侧产物"
                         % (gdx_s[0][:56], "；同时含类名/方法名 blob，是方法注册壳" if game_s else ""),
                    layer="L3-str")
    if game_s:
        return dict(cls=CLS_REAL, sub="str-game",
                    evid="引用**强**游戏侧串（res:// / 类名 / 场景文件）：%s" % game_s[0][:64],
                    layer="L3-str")
    weak_s = [x for x in strs if GAME_WEAK.search(x)]
    if weak_s:
        return dict(cls=CLS_UNK, sub="str-weak-game",
                    evid="只命中**弱**游戏词（%s）；`.rodata` 串连续排布会把相邻串一起读出，"
                         "弱词在三方 crate 的字段名 blob 里也会命中 ⇒ 不单独定案"
                         % weak_s[0][:48],
                    layer="L3-str")
    # std panic 模板串：只作弱证据，不单独定案 ⇒ unknown
    if strs and all(STD_PANIC.search(x) for x in strs[:6]) and len(strs) >= 1:
        return dict(cls=CLS_UNK, sub="str-std-only",
                    evid="只引用 std panic 模板串（弱证据，不单独定案）", layer="L3-str")
    return dict(cls=CLS_UNK, sub="no-evidence",
                evid="无 Location、无结构证据、无可判串 ⇒ 判不了", layer="L-none")


# T82 的 153 条裁决（从 f3_triage.tsv 读）
F3_LABEL = {}


def load_f3_label():
    global F3_LABEL
    F3_LABEL = {}
    if not os.path.exists(F3TSV):
        return
    started = False
    with open(F3TSV, encoding="utf-8") as fh:
        for ln in fh:
            if ln.startswith("# ---- F2-scan"):
                break                      # F2-scan 分节**单独计数**，不进 153 的算术
            if ln.startswith("vaddr\t"):
                started = True
                continue
            if not started or not ln.strip():
                continue
            p = ln.rstrip("\n").split("\t")
            if len(p) >= 5 and p[0].startswith("0x"):
                F3_LABEL[int(p[0], 16)] = p[4]



# ---------------------------------------------------------------------------
# **T93 人工裁决表**（预注册：`fixtures/global_triage_refresh_plan.txt` §2.2 / §3.2）
#
# 为什么这张表必须存在：L2 的结构规则（`struct_na` 的 A/B/C 组）只认 **std 排序/比较单态化**；
# `GraphwarModuleContainer::add_module::<M>` / `get_module::<M>` 是**本 crate 自己的泛型单态化**
# （TypeId 常量 + `dyn Any` vtable + `HashMap::insert`/`hash_one`），一个 `panic::Location` 都没有
# ⇒ 进不了按 Location 建的 527，只能落到 L5 布局 / L4 调用图扩散 ⇒ 旧快照把它们误判成
# `real-missing/prop:game`（"把已实现函数的邻居也算成 real"，T86 §134.7 第 1 条自己预告过）。
#
# 证据（**逐行**，不是"按名字猜"）：`fixtures/gap_modcontainer.tsv` 69 行 × T93 `docs/06-verification.md` (6-139.2–6-139.4) ——
# 三个等距块（x86 `0x4694f0 + i·0xa0` / `0x46a490 + i·0x170` / `0x46c5a0 + i·0x220`，独立按函数体形态复算）
# + 同构建 TypeId 常量锚定 + 装配点调用序配对（4 处 22/20/1/1）⇒ 48 条 = **2 个泛型方法的其它实例化副本**
# + 1 条 `core::ptr::drop_in_place<Weak<RefCell<..>>>`（编译器生成）⇒ **源码函数 3 个，源码级缺口 0**。
#
# 表的形状：`addr -> (sub, note)`；**地址集合运行时与 gap_modcontainer.tsv 交叉校验**（`_manual_cross_check()`），
# 少一条/多一条/子类不符 ⇒ 直接退出（不许静默放宽）。
# 应用位置 = L4/L5 **之后**（`apply_manual`），所以改判面恰好是这 49 行（自校验 S3 靠这条逐行核）。
# ---------------------------------------------------------------------------
T93_MANUAL_NA = {
# 49 行 = 48 单态化副本（A:add_module 25 型 / B:get_module 23 型）+ 1 编译器 drop glue（D）
    0x4694f0: ("own-generic-mono", "A M=GraphwarLocalPlayerManager"),
    0x469590: ("own-generic-mono", "A M=GraphwarColorManager"),
    0x469630: ("own-generic-mono", "A M=GraphwarEffectManager"),
    0x4696d0: ("own-generic-mono", "A M=GraphwarServerConnectionHandler"),
    0x469770: ("own-generic-mono", "A M=GraphwarTeamManager"),
    0x469810: ("own-generic-mono", "A M=GraphwarTickHandler"),
    0x4698b0: ("own-generic-mono", "A M=GraphwarGraphicsManager"),
    0x469950: ("own-generic-mono", "A M=GraphwarClientConnectionHandler"),
    0x4699f0: ("own-generic-mono", "A M=GraphwarBanList"),
    0x469a90: ("own-generic-mono", "A M=GraphwarModeManager"),
    0x469b30: ("own-generic-mono", "A M=GraphwarLifeManager"),
    0x469bd0: ("own-generic-mono", "A M=FunctionHistoryRecorder"),
    0x469c70: ("own-generic-mono", "A M=GraphwarGameRecorder"),
    0x469d10: ("own-generic-mono", "A M=GraphwarEntityEffectManager"),
    0x469db0: ("own-generic-mono", "A M=GraphwarFunctionManager"),
    0x469e50: ("own-generic-mono", "A M=GraphwarComputerPlayerManager"),
    0x469ef0: ("own-generic-mono", "A M=GraphwarRankManager"),
    0x469f90: ("own-generic-mono", "A M=GraphwarPlayerManager"),
    0x46a030: ("own-generic-mono", "A M=GraphwarTurnManager"),
    0x46a0d0: ("own-generic-mono", "A M=GraphwarPlanePosManager"),
    0x46a170: ("own-generic-mono", "A M=GraphwarSoldierManager"),
    0x46a210: ("own-generic-mono", "A M=GraphwarGameStateManager"),
    0x46a2b0: ("own-generic-mono", "A M=GraphwarNameManager"),
    0x46a350: ("own-generic-mono", "A M=GraphwarTargetManager"),
    0x46a3f0: ("own-generic-mono", "A M=GraphwarObstacleManager"),
    0x46a490: ("own-generic-mono", "B M=GraphwarPlayerManager"),
    0x46a600: ("own-generic-mono", "B M=GraphwarEffectManager"),
    0x46a770: ("own-generic-mono", "B M=GraphwarSoldierManager"),
    0x46a8e0: ("own-generic-mono", "B M=GraphwarGraphicsManager"),
    0x46aa50: ("own-generic-mono", "B M=GraphwarTickHandler"),
    0x46abc0: ("own-generic-mono", "B M=GraphwarModeManager"),
    0x46ad30: ("own-generic-mono", "B M=GraphwarPlanePosManager"),
    0x46aea0: ("own-generic-mono", "B M=GraphwarGameRecorder"),
    0x46b010: ("own-generic-mono", "B M=FunctionHistoryRecorder"),
    0x46b180: ("own-generic-mono", "B M=GraphwarClientConnectionHandler"),
    0x46b2f0: ("own-generic-mono", "B M=GraphwarServerConnectionHandler"),
    0x46b460: ("own-generic-mono", "B M=GraphwarComputerPlayerManager"),
    0x46b5d0: ("own-generic-mono", "B M=GraphwarColorManager"),
    0x46b740: ("own-generic-mono", "B M=GraphwarTurnManager"),
    0x46b8b0: ("own-generic-mono", "B M=GraphwarTeamManager"),
    0x46ba20: ("own-generic-mono", "B M=GraphwarNameManager"),
    0x46bb90: ("own-generic-mono", "B M=GraphwarFunctionManager"),
    0x46bd00: ("own-generic-mono", "B M=GraphwarObstacleManager"),
    0x46be70: ("own-generic-mono", "B M=GraphwarGameStateManager"),
    0x46bfe0: ("own-generic-mono", "B M=GraphwarRankManager"),
    0x46c150: ("own-generic-mono", "B M=GraphwarTargetManager"),
    0x46c2c0: ("own-generic-mono", "B M=GraphwarLifeManager"),
    0x46c430: ("own-generic-mono", "B M=GraphwarLocalPlayerManager"),
    0x527e80: ("drop-glue", "D M=GraphwarModuleContainer"),
}

MANUAL_LAYER = "L1-t93"
GAP_MODCONTAINER = os.path.join(ROOT, "fixtures", "gap_modcontainer.tsv")


def _load_gap_modcontainer():
    """读 T93 的逐行台账（只读引用，不改它）。返回 {addr: row}；只取 `group ∉ {C}` 的 49 行。"""
    if not os.path.exists(GAP_MODCONTAINER):
        return None
    rows, hdr = {}, None
    with open(GAP_MODCONTAINER, encoding="utf-8") as fh:
        for ln in fh:
            if ln.startswith("#") or not ln.strip():
                continue
            p = ln.rstrip("\n").split("\t")
            if hdr is None:
                hdr = p
                continue
            if not p[0].startswith("0x"):
                continue
            d = dict(zip(hdr, p))
            if d["linux_addr"] in ("", "—"):
                continue
            if d["group"].startswith("C"):
                continue                    # C 组 20 条**本来就在 527**（F1），不改判
            rows[int(d["linux_addr"], 16)] = d
    return rows


def _manual_cross_check():
    """返回错误串（None = 通过）。用 T93 台账交叉校验人工表的 49 个地址与子类。"""
    want = _load_gap_modcontainer()
    if want is None:
        return "缺 %s（T93 逐行台账）⇒ 人工表无法交叉校验" % GAP_MODCONTAINER
    got = set(T93_MANUAL_NA)
    if set(want) != got:
        extra = sorted("%#x" % a for a in got - set(want))
        miss = sorted("%#x" % a for a in set(want) - got)
        return "人工表与 gap_modcontainer.tsv 不一致：多 %s / 少 %s" % (extra, miss)
    bad = []
    for a, d in want.items():
        if d["subclass"] != T93_MANUAL_NA[a][0]:
            bad.append("%#x 台账=%s 人工表=%s" % (a, d["subclass"], T93_MANUAL_NA[a][0]))
    if bad:
        return "子类不一致：%s" % "; ".join(bad)
    n_own = sum(1 for v in T93_MANUAL_NA.values() if v[0] == "own-generic-mono")
    n_drop = sum(1 for v in T93_MANUAL_NA.values() if v[0] == "drop-glue")
    if (n_own, n_drop) != (48, 1):
        return "子类计数应为 48 own-generic-mono + 1 drop-glue，实为 %d + %d" % (n_own, n_drop)
    return None


def apply_manual(rows, verbose=True):
    """把 T93 已逐行取证的 49 行改判 `na:other`。**在 L4/L5 之后调用**（改判面恰好 49 行）。"""
    err = _manual_cross_check()
    if err:
        raise SystemExit("T93_MANUAL_NA 自校验失败：%s" % err)
    before = collections.Counter()
    hit = 0
    for r in rows:
        a = int(r["addr"], 16)
        ent = T93_MANUAL_NA.get(a)
        if ent is None:
            continue
        sub, note = ent
        before["%s/%s" % (r["cls"], r["sub"])] += 1
        r["cls"] = CLS_OTHER
        r["sub"] = sub
        r["layer"] = MANUAL_LAYER
        r["evid"] = ("T93 逐行证据（docs/06-verification.md (6-139.2–6-139.4) + fixtures/gap_modcontainer.tsv）：本 crate 泛型方法的"
                     "单态化副本 / 编译器 drop glue，原版源码里没有独立 `fn` ⇒ 不算缺口（%s）" % note)
        hit += 1
    if hit != len(T93_MANUAL_NA):
        raise SystemExit("apply_manual 只命中 %d/%d 行（地址不在 13,263 里？）"
                         % (hit, len(T93_MANUAL_NA)))
    if verbose:
        print("\n=== T93 人工裁决（L4/L5 之后；预注册 plan §2.2/§3.2）===")
        print("  改判 %d 行 → na:other（48 own-generic-mono + 1 drop-glue）；改判前分布：" % hit)
        for k, v in before.most_common():
            print("    %-28s %3d" % (k, v))
    return hit


# 独立于 T93 的末层。地址只来自逐项核对过的输入，不按名字相似度猜入口。
# 原版直接调用和跨架构配对证据见 fixtures/global_triage_entry_plan.txt。
def comparison_immediate(ctx, pc, value):
    """ctx.index 的第三张表也含比较常量。只剔除原指令可复核的 cmp 操作数。"""
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    decoder.detail = True
    ins = next(decoder.disasm(ctx.read(pc, 15), pc, count=1), None)
    return (ins is not None and ins.mnemonic == "cmp" and len(ins.operands) == 2
            and ins.operands[1].type == X86_OP_IMM and ins.operands[1].imm == value)


def entry_bodies(functions, owner, method, subclass):
    """按 Android 分组限定固有方法或 trait 实现。具体落点仍须唯一且与分组行号相符。"""
    impl = "" if owner == "_" else owner
    return [f for f in functions
            if f.has_body and not f.is_test and not f.is_local
            and (f.impl_type, f.name) == (impl, method)
            and (subclass != "no-loc:inherent" or not f.impl_trait)
            and (subclass != "no-loc:trait" or f.impl_trait)]


def observed_entries(ctx, starts, cov):
    """逐个验证 FDE、源函数和 Android 分组，返回允许覆盖的非 527 行。"""
    import function_coverage as fc
    from pathlib import Path

    calls, rips, imms = ctx.index()
    if (0x3c262f not in calls.get(0x4eb9d0, ())
            or 0x3c30c1 not in rips.get(0x9bac98, ())
            or ctx.rel.get(0x9bac98) != 0x3c2530):
        raise ValueError("入口核对的直接调用/GOT 正对照失败")
    targets = set(ctx.rel.values()) | set(calls)
    android = collections.defaultdict(list)
    for row in read_tsv(DENOM_TSV):
        android[row["android_addr"]].append(row)
    entries = read_tsv(ENTRIES, False)
    android_addrs = [r["android"] for r in entries if r["android"] != "—"]
    if len(entries) != 133 or len(set(android_addrs)) != len(android_addrs):
        raise ValueError("直接调用输入表缺项或重复，新增入口须同步登记执行证据")
    # Linux-only verified entries inlined (or drop-glue-only) on Android.
    linux_only = {
        0x4581d0: ({0x437cff}, "no-loc:free", "Android 0x48e130 内联（函数名推断）"),
        0x4f8770: ({0x3a3f8c}, "no-loc:inherent", "Android 内联（macOS 0x67770）"),
        0x501d50: ({0x4e3ab2, 0x4feda3}, "no-loc:trait", "Android 仅保留 4 份 drop-glue（无独立 business 符号）"),
    }
    drawers = fc.drawer_callbacks()
    out, files = {}, {}
    prev_end = 0
    for row in entries:
        s, e = (int(row[k], 16) for k in ("linux", "end"))
        mod, owner, method = (row[k] for k in ("module", "owner", "method"))
        key = "%s::%s" % (owner, method)
        if (s < prev_end or s not in starts or ctx.fde_extent(s) != (s, e)
                or any(s < addr < e for addr in ctx.fde_lo)):
            raise ValueError("%#x FDE 边界、次序或分段不符" % s)
        prev_end = e
        if (any(s < t < e for t in targets)
                or any(s < t < e and any(not s <= pc < e and not comparison_immediate(ctx, pc, t)
                                        for pc in sites)
                       for t, sites in imms.items())):
            raise ValueError("%#x FDE 内另有调用、重定位或外部跳转，需单独复核" % s)
        members = [a for a in starts if s <= a < e]
        hard = None if row["hard"] == "—" else int(row["hard"], 16)
        if [a for a in members if a in cov] != ([] if hard is None else [hard]):
            raise ValueError("%#x 与 527 地址交集不符" % s)
        if set(members).intersection(T93_MANUAL_NA):
            raise ValueError("%#x 与 T93 重叠" % s)
        probe = Path(row["probe"])
        if (probe.parts[:1] not in (("tools",), ("tests",)) or ".." in probe.parts
                or not (Path(ROOT) / probe).is_file()):
            raise ValueError("%#x 缺执行证据 %s" % (s, probe))
        if mod not in files:
            src = Path(REPO_ROOT) / "src" / mod
            paths = [src.with_suffix(".rs"), *sorted(src.glob("*.rs"))]
            files[mod] = [f for p in paths for f in fc.scan_file(str(p.relative_to(REPO_ROOT)))[0]]
        if row["android"] == "—":
            if s not in linux_only or hard is not None:
                raise ValueError("%#x Android 缺失项未登记允许清单" % s)
            exp_calls, subclass, android_note = linux_only[s]
            if set(calls.get(s, ())) != exp_calls:
                raise ValueError("%#x Linux 调用点与预期不符" % s)
            if owner == "_" and subclass != "no-loc:free":
                raise ValueError(f"{s:#x} 自由函数归类不一致")
            bodies = entry_bodies(files[mod], owner, method, subclass)
            if len(bodies) != 1:
                raise ValueError("%#x 复原函数体不唯一 %s" % (s, key))
            rep = s
            evidence = ("观测 FDE %#x..%#x，%s，%s，计于 %#x，执行见 %s"
                        % (s, e, android_note, key, rep, probe))
        else:
            matched = android[row["android"]]
            if len(matched) != 1 or any(matched[0][k] != row[k] for k in ("module", "owner", "method")):
                raise ValueError("%#x Android 同名符号不符" % s)
            sibling = matched[0]
            # Android groups by source method. The proxy alone carries the
            # project's Location. Its parent still has a distinct Linux FDE.
            via_child = s == 0x515320
            if via_child:
                proxy = drawers[-1]
                children = android[proxy["android_body"]]
                if (hard or proxy["linux_caller"] != row["linux"] or proxy["android_caller"] != row["android"]
                        or row["probe"] != "tools/drawer_callbacks.py" or sibling["ours_src"] != "—"
                        or len(children) != 1 or children[0]["src_fn_group"] != sibling["src_fn_group"]
                        or children[0]["game_loc"] != "graphwar_backend.rs:359"
                        or set(calls.get(s, ())) != {0x514ca5, 0x514e52}):
                    raise ValueError("0x515320 登记/重订阅调用或闭包分组不符")
            verdict = "denom:in" if hard or via_child else "implemented/denom:no-loc"
            if (sibling["form"] != "business" or sibling["verdict"] != verdict
                    or (sibling["game_loc"] == "0") != (hard is None)):
                raise ValueError("%#x Android 源码分组不符" % s)
            # Android 的自由函数以 "_" 代表空 owner。这里要求源码扫描器也认作自由函数。
            if owner == "_" and sibling["subclass"] != "no-loc:free":
                raise ValueError(f"{s:#x} 自由函数与 Android 台账不一致")
            bodies = entry_bodies(files[mod], owner, method, sibling["subclass"])
            if len(bodies) != 1 or (not hard and not via_child and sibling["ours_src"] !=
                                    "%s:%d" % (bodies[0].file, bodies[0].line)):
                raise ValueError("%#x 复原函数体或位置不符 %s" % (s, key))
            rep = s
            if hard:
                c = cov[hard]
                if c["module"] != mod + ".rs":
                    raise ValueError("%#x 527 模块不符" % hard)
                if c["bucket"] in ("F1", "F2") and c["name"].endswith("::" + key):
                    rep = hard
                elif c["bucket"] != "F3" or c["na_category"] != "na:ghidra-split" or hard == s:
                    raise ValueError("%#x 527 身份与 %s 不符" % (hard, key))
            evidence = ("观测 FDE %#x..%#x，Android %s %s，计于 %#x，执行见 %s"
                        % (s, e, row["android"], key, rep, probe))
        for addr in members:
            if addr == hard:   # 已有 F1/F2 或 na:ghidra-split。保留 L1 原行。
                continue
            if addr == rep:
                cls, sub = CLS_IMPL, "entry:split-loc" if hard else "entry:no-loc"
            elif addr == s:
                cls, sub = CLS_OTHER, "dup:represented"
            else:
                cls, sub = CLS_OTHER, "dup:ghidra-split"
            out[addr] = dict(cls=cls, sub=sub, layer="L6-entry" if addr == s else "L6-fde",
                             module="src/%s.rs" % mod, name=mod + ".rs::" + key if addr == s else "",
                             attributed="entry" if addr == s else "split", evid=evidence)
    # 同一控制开关，但另列闭包。它们有独立机器码，不增加独立手写方法数。
    closures = campaign_entries(ctx, starts, cov, android, fc.campaign_callbacks())
    if set(closures).intersection(out):
        raise ValueError("关卡闭包与独立入口重叠")
    out.update(closures)
    for pc, details in level_shims.entries(ctx).items():
        if pc not in starts or pc in cov or pc in out or pc in T93_MANUAL_NA:
            raise ValueError(f"{pc:#x} 关卡 FnOnce 入口与其它证据重叠或未计入 Ghidra 起点")
        out[pc] = details
    shims = button_entries(ctx, starts, cov, android, fc.button_callbacks())
    if set(shims).intersection(out):
        raise ValueError("按钮的 FnOnce 入口与其它 L6 证据重叠")
    out.update(shims)
    events = drawer_entries(ctx, starts, cov, android, drawers)
    if set(events).intersection(out):
        raise ValueError("绘制回调与其它 L6 证据重叠")
    out.update(events)
    weak = weak_entries(ctx, starts, cov, android, read_tsv(WEAK_CALLBACKS, False))
    if set(weak).intersection(out):
        raise ValueError("弱引用回调与其它 L6 证据重叠")
    out.update(weak)
    managers = manager_entries(ctx, starts, cov, android, fc.manager_callbacks())
    if set(managers).intersection(out):
        raise ValueError("管理器回调与其它 L6 证据重叠")
    out.update(managers)
    subscribers = subscriber_entries(ctx, starts, cov, android, read_tsv(SUBSCRIBERS, False))
    if set(subscribers).intersection(out):
        raise ValueError("服务端或界面回调与其它 L6 证据重叠")
    out.update(subscribers)
    replay = replay_entries(ctx, starts, cov, android, read_tsv(REPLAY_CALLBACK, False))
    if set(replay).intersection(out):
        raise ValueError("回放按钮与其它 L6 证据重叠")
    out.update(replay)
    query = ownership_collector(ctx, read_tsv(QUERIES))
    if 0x3bf230 in out or 0x3bf230 not in starts or 0x3bf230 in cov or 0x455660 not in out:
        raise ValueError("归属表查询与现有入口冲突")
    out[0x3bf230] = query
    line_collector.verify_site(ctx)
    collectors = {
        start: f"观测 GraphwarFunctionManager::{method} 的键值对筛选和取键。"
               "Linux 与 Android 同种子逐项核对，Mac Intel 保留两层闭包类型。见 tools/function_collectors.py"
        for start, method in function_collectors.linux_sites(ctx).items()
    }
    collectors[line_collector.START] = (
        f"观测 {line_collector.OWNER} 的已绘制线条取键。Linux 与 Android 核对移除顺序，"
        "Mac 双架构保留 Keys<u32, FunctionData> 映射类型。见 tools/line_collector.py")
    collectors[target_collectors.validate(ctx)] = (
        "观测 GraphwarLevelManager 的 5 个多靶布局回调。Mac 双架构保留各自的 HashSet Iter 映射类型，"
        "Linux 核对收集顺序与管理器借用。见 tools/target_collectors.py")
    collectors[turn_lists.validate(ctx)] = (
        "观测 GraphwarTurnData::get_current_turn_players 的同时回合玩家编号收集。"
        "Mac 双架构保留 Keys<u32, TurnHolder> 映射类型，五份映像逐项核对编号和容量。见 tools/turn_lists.py")
    for start, evidence in collectors.items():
        if start in out or start not in starts or start in cov:
            raise ValueError(f"{start:#x} 编号收集器与已有指认冲突")
        out[start] = dict(
            cls=CLS_STD, sub="spec-from-iter", layer="L6-collect",
            name="alloc::vec::spec_from_iter_nested::SpecFromIterNested::from_iter",
            module="—", attributed="entry", evid=evidence)
    retained = retain_entries(ctx, starts, cov, read_tsv(retain_sites.OUT, False))
    if set(retained).intersection(out):
        raise ValueError("retain 特化与其它 L6 证据重叠")
    out.update(retained)
    cyclic = cyclic_entries(ctx, starts, cov, read_tsv(cyclic_sites.OUT, False))
    if set(cyclic).intersection(out):
        raise ValueError("Rc 构造特化与其它 L6 证据重叠")
    out.update(cyclic)
    contacts = contact_entries(ctx, starts, cov, read_tsv(contact_sites.OUT, False))
    if set(contacts).intersection(out):
        raise ValueError("命中排序和哈希特化与其它 L6 证据重叠")
    out.update(contacts)
    turn = turn_entries(ctx, starts, cov, read_tsv(turn_sites.OUT, False))
    if set(turn).intersection(out):
        raise ValueError("轮次初始化特化与其它 L6 证据重叠")
    out.update(turn)
    for addr, name in value_sites.validate(ctx).items():
        if addr not in starts or addr in out or addr in cov:
            raise ValueError(f"{addr:#x} 管理器表操作入口冲突")
        value_calls = value_sites.SITES[addr]
        if any(parent not in value_sites.SITES and cov[parent]["bucket"] != "F1"
               for parent in value_calls.values()):
            raise ValueError(f"{addr:#x} 管理器表操作调用方")
        out[addr] = dict(
            cls=CLS_STD, sub="spec-from-iter" if addr == value_sites.COLLECT else "spec-hash",
            layer="L6-value", module="—", name=name, attributed="entry",
            evid=(f"观测 Linux 调用点 {', '.join(hex(pc) for pc in value_calls)}。"
                  "八份 Mac 特化名及两份 ELF 的写入和查询见 tools/value_tables_oracle.py"))
    for addr, name in server_table_sites.validate(ctx).items():
        if addr not in starts or addr in out or addr in cov:
            raise ValueError(f"{addr:#x} 服务端连接表操作入口冲突")
        sites = server_table_sites.SITES[addr]
        if any(parent not in server_table_sites.SITES and cov[parent]["bucket"] != "F1"
               for parent in sites.values()):
            raise ValueError(f"{addr:#x} 服务端连接表操作调用方")
        out[addr] = dict(
            cls=CLS_STD, sub="spec-hash", layer="L6-socket", module="—",
            name=name, attributed="entry",
            evid=(f"观测 Linux 调用点 {', '.join(hex(pc) for pc in sites)}。"
                  "八份 Mac 特化名、Android BL 与 Linux 服务端读写见 tools/server_tick_oracle.py"))
    if out.get(ban_sites.LOOKUP, {}).get("cls") != CLS_IMPL:
        raise ValueError("缺少连接封禁查询入口")
    for addr, name in ban_sites.validate(ctx).items():
        if addr not in starts or addr in out or addr in cov:
            raise ValueError(f"{addr:#x} 封禁地址集合查询与其他入口冲突")
        sites = ban_sites.SITES[addr] or {ban_sites.TAIL: ban_sites.LOOKUP}
        out[addr] = dict(
            cls=CLS_STD, sub="spec-hash", layer="L6-ban", module="—",
            name=name, attributed="entry",
            evid=(f"观测 Linux {'尾跳' if addr == ban_sites.CONTAINS else '调用点'} "
                  f"{', '.join(hex(pc) for pc in sites)}。"
                  "Mac 具名特化和五份原版握手见 tools/ban_lookup_oracle.py"))
    if out.get(time_probe_sites.PRIMARY, {}).get("cls") != CLS_IMPL:
        raise ValueError("TimeProbe 主入口未登记")
    for addr, sites in time_probe_sites.validate(ctx).items():
        if addr not in starts or addr in out or addr in cov:
            raise ValueError(f"{addr:#x} TimeProbe 析构入口冲突")
        out[addr] = dict(
            cls=CLS_OTHER, sub="drop-glue", layer="L6-time", module="—", attributed="entry",
            name="core::ptr::drop_in_place<graphwarrust::time_probe::TimeProbe>",
            evid=(f"观测 调用点 {', '.join(hex(pc) for pc in sites)}。与 0x501d50 逐指令核对，"
                  "仅相对位移不同，见 tools/time_probe_drop_oracle.py"))
    for addr, (role, name, evidence) in media_drop_sites.validate(ctx, starts).items():
        if addr not in starts or addr in out or addr in cov:
            raise ValueError(f"{addr:#x} 根节点析构入口冲突")
        out[addr] = dict(
            cls=CLS_STD if role == "spec-rc" else CLS_OTHER, sub=role, layer="L6-media",
            module="—", name=name, attributed="entry" if name else "fragment",
            evid=evidence + "，见 tools/media_drop_sites.py")
    parser = parser_entries(ctx, starts, cov)
    if set(parser).intersection(out):
        raise ValueError("正则分词与其它 L6 证据重叠")
    out.update(parser)
    hook = panic_entries(ctx, starts, cov, android)
    if set(hook).intersection(out) or {0x4b8bd0, 0x44e6f0} - out.keys():
        raise ValueError("panic 回调与安装及版本入口不符")
    out.update(hook)
    # 0x500810 registers four methods. The other two addresses (registrar
    # and metadata builder) stay inside the historical 527, marked C-23.
    fc.room_registration_conflicts()
    reg = 0x500810
    lo, hi = ctx.fde_extent(reg)
    if (reg not in starts or reg in cov or reg in out or lo != reg
            or sum(lo <= pc < hi for pc in calls.get(0x4dec00, ())) != 2):
        raise ValueError("C-23 入口或二次调用不符")
    out[reg] = dict(cls=CLS_GDX, sub="register:methods", layer="L6-register",
                    module="src/graphwar_function_input.rs", name="GraphwarFunctionInput 注册器",
                    attributed="entry", evid="观测 注册四个方法，两次调用 0x4dec00。见 tools/lan_entry_oracle.py")
    out.update(classdb_entries(ctx, starts, cov, out))
    out.update(rng_entries(ctx, starts, cov, out))
    out.update(diagnostic_entries(ctx, starts, cov, out))
    for pc, name in mutation_sites.validate(ctx).items():
        if pc not in starts or pc in cov or pc in out:
            raise ValueError(f'{pc:#x}: mutation specialization collision')
        collect = pc == mutation_sites.COLLECT
        note = ("0x4ee5c9 收集旧区间，非空时在 0x4ee5ec 释放" if collect else
                "0x3be7d0 内四个直接调用。处理替换迭代器并恢复尾段")
        out[pc] = dict(cls=CLS_STD if collect else CLS_OTHER, sub="spec-from-iter" if collect else "drop-glue",
                       layer="L6-mutation", module="—", name=name, attributed="entry",
                       evid=f"观测 {note}。Android 析构符号与 Mac 双架构完整类型，见 tools/function_mutation.py")
    for pc, (sub, name, note) in startup_sites.entries(ctx).items():
        if pc not in starts or pc in cov or pc in out:
            raise ValueError(f'{pc:#x}: startup entry collision')
        module = "src/graphwar_root_node.rs" if sub == "macro-derive" else "—"
        out[pc] = dict(cls=CLS_STD if sub in ("spec-trim", "spec-from-iter") else CLS_OTHER, sub=sub,
                       layer="L6-startup", module=module, name=name, attributed="entry",
                       evid=f"观测 {note}。见 tools/startup_sites.py")
    for pc, (sub, module, name, note) in enum_codec_sites.entries(ctx).items():
        if pc not in starts or pc in cov or pc in out or pc in T93_MANUAL_NA:
            raise ValueError(f'{pc:#x}: serde entry collision')
        out[pc] = dict(cls=CLS_OTHER, sub=sub, layer="L6-codec",
                       module=f"src/{module}.rs", name=name,
                       attributed="fragment" if sub.startswith("dup:") else "entry",
                       evid=f"观测 {note}。见 tools/enum_codec_oracle.py")
    out.update(audit194_entries(starts, cov, out))
    out.update(unknown_b_entries(starts, cov, out))
    out.update(unknown_c_entries(starts, cov, out))
    out.update(v2_task_b_entries(starts, cov, out))
    out.update(v2_c23_entries(starts, cov, out))
    out.update(v2_d12_entries(starts, cov, out))
    out.update(v2_d34_entries(starts, cov, out))
    out.update(v2_e13_entries(starts, cov, out))
    out.update(v2_e2_entries(starts, cov, out))
    out.update(v2_g13_entries(starts, cov, out))
    out.update(v2_g46_entries(starts, cov, out))
    import global_triage_v3
    out.update(global_triage_v3.v3_entries(ROOT, starts, cov, out, T93_MANUAL_NA))
    import teamwork_followup
    out.update(teamwork_followup.entries(ROOT, starts, cov, out, T93_MANUAL_NA))
    import entry_review
    out.update(entry_review.entries(ROOT, starts, cov, out, T93_MANUAL_NA))
    out.update(fde_review.entries(ROOT, starts, cov, out, T93_MANUAL_NA))
    grid = grid_sites.validate(ctx)
    if out.get(grid_sites.OCCUPANTS, {}).get("name") != grid.pop(grid_sites.OCCUPANTS):
        raise ValueError("路径计算的占位表特化与 G5 冲突")
    for addr, name in grid.items():
        if addr not in starts or addr in out or addr in cov:
            raise ValueError(f"{addr:#x} 路径计算插入与其他入口冲突")
        out[addr] = dict(
            cls=CLS_STD, sub="spec-hash", layer="L6-grid", module="—",
            name=name, attributed="entry",
            evid=(f"观测 Linux 0x467530 调用点 {', '.join(hex(pc) for pc in grid_sites.CALLS[addr])}。"
                  "Mac 双架构具名特化与 Linux 网格执行见 tools/path_grid_oracle.py"))
    return out


AUDIT194_GROUPS = (
    ("g1", "audit194_g1_typeid.tsv", "tools/audit194_g1_typeid.py"),
    ("g2", "audit194_g2_mgrdrop.tsv", "tools/audit194_g2_mgrdrop.py"),
    ("g3", "audit194_g3_fdesplit.tsv", "tools/audit194_g3_fdesplit.py"),
    ("g4", "audit194_g4_dropmutex.tsv", "tools/audit194_g4_dropmutex.py"),
    ("g5", "audit194_g5_hashbrown.tsv", "tools/audit194_g5_hashbrown.py"),
    ("g6", "audit194_g6_libs.tsv", "tools/audit194_g6_libs.py"),
)
AUDIT194_EXPECTED_COUNT = 194

UNKNOWN_B_GROUPS = (
    ("core", "unknown_b_core.tsv", "tools/unknown_b_core.py", 39),
    ("std", "unknown_b_std.tsv", "tools/unknown_b_std.py", 66),
    ("weak", "unknown_b_weak.tsv", "tools/unknown_b_weak.py", 16),
)
UNKNOWN_B_EXPECTED_COUNT = 121

UNKNOWN_C_GROUPS = (
    ("mid", "unknown_c_mid.tsv", "tools/unknown_c_mid.py", 167),
    ("edge", "unknown_c_edge.tsv", "tools/unknown_c_edge.py", 97),
)
UNKNOWN_C_EXPECTED_COUNT = 264

V2_TASK_B_SUPERSEDED = frozenset({
    0x43d1c0, 0x460c20, 0x438220, 0x438780, 0x438830, 0x537c80,
})
V2_C23_PRIOR_L6 = frozenset({
    0x4846d0, 0x5091f0, 0x524520, 0x524920, 0x525830, 0x525a30, 0x526390,
})
V2_G13_FAMILY_SUB = {
    "std_fmt_write_string": "spec-fmt",
    "std_fmt_debug_error": "spec-fmt",
    "std_sync_tls_io": "spec-std",
    "hashbrown_swisstable": "spec-hash",
    "gdext_class_name_init": "godot-core",
    "gdext_drop_glue": "godot-core",
    "gdext_glue": "godot-core",
    "libcxxabi_demangle": "dep:libc++abi",
    "http_reqwest_hyper_net": "third-party",
    "libunwind_runtime": "dep:libunwind",
    "ring_crypto_asm": "dep:ring",
    "neli_netlink": "dep:neli",
    "openh264_codec": "dep:openh264",
    "clap_cli": "dep:clap",
    "bytes_alloc_collections": "third-party",
}
V2_G46_FAMILY_SUB = {
    "ring_crypto_asm": "dep:ring",
    "std_fmt_write_char": "spec-fmt",
    "std_thread_spawn_closure": "spec-std",
}


def _check_clean_fields(tsv_name, addr, *fields):
    for field in fields:
        if "\t" in field or "\n" in field or "\r" in field:
            raise ValueError(f"{tsv_name} {addr:#x}: control char in field")


def v2_task_b_entries(starts, cov, previous):
    """加载 Campaign v2 Task B（8 条复核/C-08 收口，覆盖 V2_TASK_B_SUPERSEDED 6 址）。"""
    tsv_name = "v2_task_b_review.tsv"
    tool_path = "tools/v2_task_b_review.py"
    starts_set = set(starts)
    allowed_cls = (CLS_IMPL, CLS_STD, CLS_GDX, CLS_OTHER)
    rows = read_tsv(os.path.join(ROOT, "fixtures", tsv_name), need_hex_first=False)
    if len(rows) != 8:
        raise ValueError(f"{tsv_name}: expected 8 rows, got {len(rows)}")
    out = {}
    for row in rows:
        addr = int(row["addr"], 16)
        if addr not in starts_set:
            raise ValueError(f"{tsv_name} {addr:#x}: not in Ghidra starts")
        if addr in cov or addr in T93_MANUAL_NA or addr in out:
            raise ValueError(f"{tsv_name} {addr:#x}: address collision")
        if addr in previous and addr not in V2_TASK_B_SUPERSEDED:
            raise ValueError(f"{tsv_name} {addr:#x}: unexpected L6 collision")
        cls = row["proposed_cls"].strip()
        sub = row["proposed_sub"].strip()
        grade = row["evidence_grade"].strip()
        sym = row["concrete_symbol"].strip()
        tid = row["task_id"].strip()
        verdict = row["verdict"].strip()
        callers_s = row["linux_callers_and_slots"].strip()
        if cls not in allowed_cls or not sub or not sym or grade not in ("逐位", "观测"):
            raise ValueError(f"{tsv_name} {addr:#x}: invalid cls/sub/sym/grade")
        _check_clean_fields(tsv_name, addr, cls, sub, sym, tid, verdict, callers_s)
        if sub == "closure:recovered":
            m = re.search(r"graphwarrust::([a-z0-9_]+)::", sym)
            if not m:
                raise ValueError(f"{tsv_name} {addr:#x}: closure:recovered missing module in symbol")
            module = f"src/{m.group(1)}.rs"
            attributed = "closure"
        else:
            module = "—"
            attributed = "entry"
        evid = f"{grade} {tid} ({verdict}) {callers_s}；见 fixtures/{tsv_name} 与 {tool_path}"
        out[addr] = dict(
            cls=cls, sub=sub, layer="L6-v2-task-b", module=module,
            name=sym, attributed=attributed, evid=evid,
        )
    if not V2_TASK_B_SUPERSEDED.issubset(out):
        raise ValueError(f"{tsv_name}: missing V2_TASK_B_SUPERSEDED addresses")
    return out


def v2_c23_entries(starts, cov, previous):
    """加载 Campaign v2 Task C2/C3（117 条在分母父 FDE；7 条已在 L6-unknown-b-std 保持一致，新增 110 条）。"""
    tsv_name = "v2_task_c23_parents.tsv"
    tool_path = "tools/v2_task_c23_parents.py"
    starts_set = set(starts)
    allowed_cls = (CLS_STD, CLS_GDX, CLS_OTHER)
    rows = read_tsv(os.path.join(ROOT, "fixtures", tsv_name), need_hex_first=False)
    if len(rows) != 136:
        raise ValueError(f"{tsv_name}: expected 136 rows, got {len(rows)}")
    out = {}
    in_denom = 0
    prior_matched = set()
    for row in rows:
        if row.get("in_ghidra_13263") != "true":
            continue
        in_denom += 1
        addr = int(row["addr"], 16)
        if addr not in starts_set:
            raise ValueError(f"{tsv_name} {addr:#x}: in_ghidra_13263=true but not in Ghidra starts")
        if row.get("verdict") != "resolved":
            raise ValueError(f"{tsv_name} {addr:#x}: verdict != resolved")
        cls = row["proposed_cls"].strip()
        sub = row["proposed_sub"].strip()
        grade = row["evidence_grade"].strip()
        sym = row["concrete_symbol"].strip()
        owner = row["owner_or_caller"].strip()
        subtask = row["subtask"].strip()
        if cls not in allowed_cls or not sub or not sym or grade not in ("逐位", "观测"):
            raise ValueError(f"{tsv_name} {addr:#x}: invalid cls/sub/sym/grade")
        _check_clean_fields(tsv_name, addr, cls, sub, sym, owner, subtask)
        if addr in V2_C23_PRIOR_L6:
            prev = previous.get(addr)
            if not prev or prev["cls"] != cls or prev["sub"] != sub:
                raise ValueError(f"{tsv_name} {addr:#x}: prior L6 mismatch")
            prior_matched.add(addr)
            continue
        if addr in cov or addr in previous or addr in T93_MANUAL_NA or addr in out:
            raise ValueError(f"{tsv_name} {addr:#x}: address collision")
        evid = f"{grade} {subtask} {owner}；见 fixtures/{tsv_name} 与 {tool_path}"
        out[addr] = dict(
            cls=cls, sub=sub, layer="L6-v2-c23", module="—",
            name=sym, attributed="entry", evid=evid,
        )
    if in_denom != 117 or prior_matched != V2_C23_PRIOR_L6 or len(out) != 110:
        raise ValueError(
            f"{tsv_name}: expected 117 in-denom (7 prior + 110 new), got {in_denom}/{len(prior_matched)}/{len(out)}"
        )
    return out


def v2_d12_entries(starts, cov, previous):
    """加载 Campaign v2 Task D1/D2（95 条游戏直调未知 FDE，0x4eb2c0 在 SG-02 后已接入）。"""
    tsv_name = "v2_task_d12_calls.tsv"
    tool_path = "tools/v2_task_d12_calls.py"
    starts_set = set(starts)
    allowed_cls = (CLS_STD, CLS_GDX, CLS_OTHER, CLS_REAL)
    rows = read_tsv(os.path.join(ROOT, "fixtures", tsv_name), need_hex_first=False)
    if len(rows) != 95:
        raise ValueError(f"{tsv_name}: expected 95 rows, got {len(rows)}")
    out = {}
    for row in rows:
        addr = int(row["addr"], 16)
        if addr not in starts_set:
            raise ValueError(f"{tsv_name} {addr:#x}: not in Ghidra starts")
        if addr in cov or addr in previous or addr in T93_MANUAL_NA or addr in out:
            raise ValueError(f"{tsv_name} {addr:#x}: address collision")
        cls = row["cls"].strip()
        sub = row["sub"].strip()
        grade = row["evidence_grade"].strip()
        sym = row["concrete_symbol"].strip()
        owner = row["owner_or_caller"].strip()
        part = row["partition"].strip()
        if cls not in allowed_cls or not sub or not sym or grade not in ("逐位", "观测"):
            raise ValueError(f"{tsv_name} {addr:#x}: invalid cls/sub/sym/grade")
        _check_clean_fields(tsv_name, addr, cls, sub, sym, owner, part)
        module = "—"
        if cls == CLS_REAL:
            m = re.search(r"graphwarrust::([a-z0-9_]+)::", sym)
            if m:
                module = f"src/{m.group(1)}.rs"
        evid = f"{grade} {part} {owner}；见 fixtures/{tsv_name} 与 {tool_path}"
        # Keep the v2 observation intact while reporting the live implementation.
        if addr == 0x4EB2C0:
            if (cls, sub, sym) != (CLS_REAL, "entry:no-loc", "graphwarrust::effect_drawer::EffectDrawer::clear_state"):
                raise ValueError(f"{tsv_name} {addr:#x}: expected the historical SG-02 boundary")
            cls = CLS_IMPL
            evid += "；SG-02 已接入，见 fixtures/v3_gap_b2_effect_drawer.tsv"
        out[addr] = dict(
            cls=cls, sub=sub, layer="L6-v2-d12", module=module,
            name=sym, attributed="entry", evid=evid,
        )
    return out


def v2_d34_entries(starts, cov, previous):
    """加载 Campaign v2 Task D3/D4（40 条 GOT/LEA 游戏关联未知 FDE，0x4b9490 保留历史缺口，现接延后回溯）。"""
    tsv_name = "v2_task_d34_calls_lea.tsv"
    tool_path = "tools/v2_task_d34_calls_lea.py"
    starts_set = set(starts)
    allowed_cls = (CLS_STD, CLS_GDX, CLS_OTHER, CLS_REAL)
    rows = read_tsv(os.path.join(ROOT, "fixtures", tsv_name), need_hex_first=False)
    if len(rows) != 40:
        raise ValueError(f"{tsv_name}: expected 40 rows, got {len(rows)}")
    out = {}
    for row in rows:
        addr = int(row["addr"], 16)
        if addr not in starts_set:
            raise ValueError(f"{tsv_name} {addr:#x}: not in Ghidra starts")
        if addr in cov or addr in previous or addr in T93_MANUAL_NA or addr in out:
            raise ValueError(f"{tsv_name} {addr:#x}: address collision")
        if row.get("verdict") != "resolved":
            raise ValueError(f"{tsv_name} {addr:#x}: verdict != resolved")
        cls = row["proposed_cls"].strip()
        sub = row["proposed_sub"].strip()
        grade = row["evidence_grade"].strip()
        sym = row["concrete_symbol"].strip()
        owner = row["owner_or_caller"].strip()
        subtask = row["subtask"].strip()
        if cls not in allowed_cls or not sub or not sym or grade not in ("逐位", "观测"):
            raise ValueError(f"{tsv_name} {addr:#x}: invalid cls/sub/sym/grade")
        _check_clean_fields(tsv_name, addr, cls, sub, sym, owner, subtask)
        module = "—"
        if cls == CLS_REAL:
            m = re.search(r"graphwarrust::([a-z0-9_]+)::", sym)
            if m:
                module = f"src/{m.group(1)}.rs"
        evid = f"{grade} {subtask} {owner}；见 fixtures/{tsv_name} 与 {tool_path}"
        if addr == 0x4B9490:
            old = '"graphwarrust::backtracer::signal_handler [Linux-only extern ""C"" fn(c_int) for SIGUSR1/SIGUSR2]"'
            if (cls, sub, module, sym) != (CLS_REAL, "backtracer", "src/backtracer.rs", old):
                raise ValueError(f"{tsv_name} {addr:#x}: expected the historical SG-03 signal")
            cls, sub, sym = CLS_IMPL, "entry:no-loc", "graphwarrust::backtracer::handle_interrupt"
            evid += "；SG-03 名称据 Linux 2.0.50 推断，抓栈延后，见 docs/06-verification.md §235 与 fixtures/v3_gap_b3_signal_handler.tsv"
        out[addr] = dict(
            cls=cls, sub=sub, layer="L6-v2-d34", module=module,
            name=sym, attributed="entry", evid=evid,
        )
    return out


def v2_e13_entries(starts, cov, previous):
    """加载 Campaign v2 Task E1/E3（仅 280 条 verdict=resolved；6 条 unknown 保持 unknown）。"""
    tsv_name = "v2_task_e13_short.tsv"
    tool_path = "tools/v2_task_e13_short.py"
    starts_set = set(starts)
    allowed_cls = (CLS_STD, CLS_GDX, CLS_OTHER)
    rows = read_tsv(os.path.join(ROOT, "fixtures", tsv_name), need_hex_first=False)
    if len(rows) != 286:
        raise ValueError(f"{tsv_name}: expected 286 rows, got {len(rows)}")
    out = {}
    for row in rows:
        if row.get("verdict") != "resolved":
            continue
        addr = int(row["addr"], 16)
        if addr not in starts_set:
            raise ValueError(f"{tsv_name} {addr:#x}: not in Ghidra starts")
        if addr in cov or addr in previous or addr in T93_MANUAL_NA or addr in out:
            raise ValueError(f"{tsv_name} {addr:#x}: address collision")
        cls = row["proposed_cls"].strip()
        sub = row["proposed_sub"].strip()
        grade = row["evidence_grade"].strip()
        sym = row["concrete_symbol"].strip()
        subtask = row["subtask"].strip()
        rbg = row["raw_byte_group"].strip()
        if cls not in allowed_cls or not sub or not sym or grade not in ("逐位", "观测"):
            raise ValueError(f"{tsv_name} {addr:#x}: invalid cls/sub/sym/grade")
        _check_clean_fields(tsv_name, addr, cls, sub, sym, subtask, rbg)
        evid = f"{grade} {subtask} {rbg}；见 fixtures/{tsv_name} 与 {tool_path}"
        out[addr] = dict(
            cls=cls, sub=sub, layer="L6-v2-e13", module="—",
            name=sym, attributed="entry", evid=evid,
        )
    if len(out) != 280:
        raise ValueError(f"{tsv_name}: expected 280 resolved rows, got {len(out)}")
    return out


def v2_e2_entries(starts, cov, previous):
    """加载 Campaign v2 Task E2（仅 265 条 verdict=resolved；8 条 unknown 保持 unknown）。"""
    tsv_name = "v2_task_e2_short.tsv"
    tool_path = "tools/v2_task_e2_short.py"
    starts_set = set(starts)
    allowed_cls = (CLS_STD, CLS_GDX, CLS_OTHER)
    rows = read_tsv(os.path.join(ROOT, "fixtures", tsv_name), need_hex_first=False)
    if len(rows) != 273:
        raise ValueError(f"{tsv_name}: expected 273 rows, got {len(rows)}")
    out = {}
    for row in rows:
        if row.get("verdict") != "resolved":
            continue
        addr = int(row["addr"], 16)
        if addr not in starts_set:
            raise ValueError(f"{tsv_name} {addr:#x}: not in Ghidra starts")
        if addr in cov or addr in previous or addr in T93_MANUAL_NA or addr in out:
            raise ValueError(f"{tsv_name} {addr:#x}: address collision")
        cls = row["proposed_cls"].strip()
        sub = row["proposed_sub"].strip()
        grade = row["evidence_grade"].strip()
        sym = row["concrete_symbol"].strip()
        rbg = row["raw_byte_group"].strip()
        if cls not in allowed_cls or not sub or not sym or grade not in ("逐位", "观测"):
            raise ValueError(f"{tsv_name} {addr:#x}: invalid cls/sub/sym/grade")
        _check_clean_fields(tsv_name, addr, cls, sub, sym, rbg)
        evid = f"{grade} E2 {rbg}；见 fixtures/{tsv_name} 与 {tool_path}"
        out[addr] = dict(
            cls=cls, sub=sub, layer="L6-v2-e2", module="—",
            name=sym, attributed="entry", evid=evid,
        )
    if len(out) != 265:
        raise ValueError(f"{tsv_name}: expected 265 resolved rows, got {len(out)}")
    return out


def v2_g13_entries(starts, cov, previous):
    """加载 Campaign v2 Task G1-G3（仅 106 条 verdict=resolved；943 条 preclass 不入表）。"""
    tsv_name = "v2_task_g13_preclass.tsv"
    tool_path = "tools/v2_task_g13_preclass.py"
    starts_set = set(starts)
    allowed_cls = (CLS_STD, CLS_GDX, CLS_OTHER)
    rows = read_tsv(os.path.join(ROOT, "fixtures", tsv_name), need_hex_first=False)
    if len(rows) != 1049:
        raise ValueError(f"{tsv_name}: expected 1049 rows, got {len(rows)}")
    out = {}
    for row in rows:
        if row.get("verdict") != "resolved":
            continue
        addr = int(row["addr"], 16)
        if addr not in starts_set:
            raise ValueError(f"{tsv_name} {addr:#x}: not in Ghidra starts")
        if addr in cov or addr in previous or addr in T93_MANUAL_NA or addr in out:
            raise ValueError(f"{tsv_name} {addr:#x}: address collision")
        cls = row["proposed_cls"].strip()
        fam = row["preclass_family"].strip()
        sub = V2_G13_FAMILY_SUB.get(fam, "")
        grade = row["evidence_grade"].strip()
        bucket = row["bucket"].strip()
        bin_ev = row["binary_evidence"].strip()
        lead_ev = bin_ev.split(";")[0].strip() if bin_ev else fam
        sym = f"{fam} ({lead_ev})"
        if cls not in allowed_cls or not sub or not sym or grade not in ("逐位", "观测"):
            raise ValueError(f"{tsv_name} {addr:#x}: invalid cls/sub/sym/grade (fam={fam!r})")
        _check_clean_fields(tsv_name, addr, cls, sub, sym, bucket, fam)
        evid = f"{grade} {bucket} {fam}；见 fixtures/{tsv_name} 与 {tool_path}"
        out[addr] = dict(
            cls=cls, sub=sub, layer="L6-v2-g13", module="—",
            name=sym, attributed="entry", evid=evid,
        )
    if len(out) != 106:
        raise ValueError(f"{tsv_name}: expected 106 resolved rows, got {len(out)}")
    return out


def v2_g46_entries(starts, cov, previous):
    """加载 Campaign v2 Task G4-G6（仅 66 条 verdict=resolved；618 条 preclass 不入表）。"""
    tsv_name = "v2_task_g46_preclass.tsv"
    tool_path = "tools/v2_task_g46_preclass.py"
    starts_set = set(starts)
    allowed_cls = (CLS_STD, CLS_GDX, CLS_OTHER)
    rows = read_tsv(os.path.join(ROOT, "fixtures", tsv_name), need_hex_first=False)
    if len(rows) != 684:
        raise ValueError(f"{tsv_name}: expected 684 rows, got {len(rows)}")
    out = {}
    for row in rows:
        if row.get("verdict") != "resolved":
            continue
        addr = int(row["addr"], 16)
        if addr not in starts_set:
            raise ValueError(f"{tsv_name} {addr:#x}: not in Ghidra starts")
        if addr in cov or addr in previous or addr in T93_MANUAL_NA or addr in out:
            raise ValueError(f"{tsv_name} {addr:#x}: address collision")
        cls = row["proposed_cls"].strip()
        fam = row["preclass_family"].strip()
        sub = V2_G46_FAMILY_SUB.get(fam, "")
        grade = row["evidence_grade"].strip()
        bucket = row["bucket"].strip()
        sym = row["concrete_symbol"].strip()
        if cls not in allowed_cls or not sub or not sym or sym in ("-", "—") or grade not in ("逐位", "观测"):
            raise ValueError(f"{tsv_name} {addr:#x}: invalid cls/sub/sym/grade (fam={fam!r})")
        _check_clean_fields(tsv_name, addr, cls, sub, sym, bucket, fam)
        evid = f"{grade} {bucket} {fam}；见 fixtures/{tsv_name} 与 {tool_path}"
        out[addr] = dict(
            cls=cls, sub=sub, layer="L6-v2-g46", module="—",
            name=sym, attributed="entry", evid=evid,
        )
    if len(out) != 66:
        raise ValueError(f"{tsv_name}: expected 66 resolved rows, got {len(out)}")
    return out


def unknown_b_entries(starts, cov, previous):
    """逐地址加载 Task B 三组 121 条跨台账未知地址审计（fixtures/unknown_b_*.tsv）。"""
    starts_set = set(starts)
    allowed_cls = (CLS_IMPL, CLS_STD, CLS_GDX, CLS_OTHER)
    out = {}
    for group, tsv_name, tool_path, expected_n in UNKNOWN_B_GROUPS:
        path = os.path.join(ROOT, "fixtures", tsv_name)
        rows = read_tsv(path, need_hex_first=False)
        if len(rows) != expected_n:
            raise ValueError(f"{tsv_name}: expected {expected_n} rows, got {len(rows)}")
        for row in rows:
            addr = int(row["addr"], 16)
            if addr not in starts_set:
                raise ValueError(f"{tsv_name} {addr:#x}: not in Ghidra starts")
            if addr in cov or addr in previous or addr in T93_MANUAL_NA or addr in out:
                raise ValueError(f"{tsv_name} {addr:#x}: address collision")
            if row.get("verdict") != "resolved":
                continue
            cls = (row.get("proposed_cls") or row.get("cls") or "").strip()
            if cls == CLS_UNK:
                continue
            sub = (row.get("proposed_sub") or row.get("sub") or "").strip()
            grade = (row.get("evidence_grade") or "").strip()
            sym = (row.get("concrete_symbol") or "").strip()
            owner = (row.get("owner_or_caller") or "").strip()
            if cls not in allowed_cls:
                raise ValueError(f"{tsv_name} {addr:#x}: disallowed cls={cls!r}")
            if not sub or not sym or grade not in ("逐位", "观测"):
                raise ValueError(f"{tsv_name} {addr:#x}: invalid sub/symbol/grade")
            for field in (cls, sub, sym, owner):
                if "\t" in field or "\n" in field or "\r" in field:
                    raise ValueError(f"{tsv_name} {addr:#x}: control char in field")
            if sub == "closure:recovered":
                m = re.search(r"\b(src/[A-Za-z0-9_]+\.rs)\b", owner)
                if not m:
                    raise ValueError(f"{tsv_name} {addr:#x}: closure:recovered missing src/*.rs module in owner")
                module = m.group(1)
                attributed = "closure"
            elif sub == "dup:ghidra-split":
                module = "—"
                attributed = "fragment"
            else:
                module = "—"
                attributed = "entry"
            evid = f"{grade} {owner}；见 fixtures/{tsv_name} 与 {tool_path}"
            out[addr] = dict(
                cls=cls,
                sub=sub,
                layer=f"L6-unknown-b-{group}",
                module=module,
                name=sym,
                attributed=attributed,
                evid=evid,
            )
    if len(out) != UNKNOWN_B_EXPECTED_COUNT:
        raise ValueError(
            f"unknown_b_entries: expected {UNKNOWN_B_EXPECTED_COUNT} unique addrs, got {len(out)}"
        )
    return out


def unknown_c_entries(starts, cov, previous):
    """逐地址加载 Task C 两组 264 条边界/切段/无 FDE 未知地址审计（fixtures/unknown_c_*.tsv）。"""
    starts_set = set(starts)
    allowed_cls = (CLS_IMPL, CLS_STD, CLS_GDX, CLS_OTHER)
    out = {}
    for group, tsv_name, tool_path, expected_n in UNKNOWN_C_GROUPS:
        path = os.path.join(ROOT, "fixtures", tsv_name)
        rows = read_tsv(path, need_hex_first=False)
        if len(rows) != expected_n:
            raise ValueError(f"{tsv_name}: expected {expected_n} rows, got {len(rows)}")
        for row in rows:
            addr = int(row["addr"], 16)
            if addr not in starts_set:
                raise ValueError(f"{tsv_name} {addr:#x}: not in Ghidra starts")
            if addr in cov or addr in previous or addr in T93_MANUAL_NA or addr in out:
                raise ValueError(f"{tsv_name} {addr:#x}: address collision")
            if row.get("verdict") != "resolved":
                continue
            cls = (row.get("proposed_cls") or "").strip()
            if cls == CLS_UNK:
                continue
            sub = (row.get("proposed_sub") or "").strip()
            grade = (row.get("evidence_grade") or row.get("grade") or "").strip()
            if group == "mid":
                pf_lo = row.get("parent_fde_lo", "").strip()
                pf_hi = row.get("parent_fde_hi", "").strip()
                enc_a = row.get("enc_insn_addr", "").strip()
                enc_d = row.get("enc_delta", "").strip()
                p_id = row.get("parent_identity", "-").strip()
                sym = f"mid-insn({pf_lo}..{pf_hi}, +{enc_d}@{enc_a})"
                owner = f"parent={pf_lo}..{pf_hi} ({p_id})"
            else:
                sym = (row.get("concrete_symbol") or "").strip()
                pf = (row.get("parent_fde") or "-").strip()
                role = (row.get("cfg_role") or "-").strip()
                owner = f"parent={pf} ({role})"
            if cls not in allowed_cls:
                raise ValueError(f"{tsv_name} {addr:#x}: disallowed cls={cls!r}")
            if not sub or not sym or grade not in ("逐位", "观测"):
                raise ValueError(f"{tsv_name} {addr:#x}: invalid sub/symbol/grade")
            for field in (cls, sub, sym, owner):
                if "\t" in field or "\n" in field or "\r" in field:
                    raise ValueError(f"{tsv_name} {addr:#x}: control char in field")
            if sub == "dup:ghidra-split":
                attributed = "fragment"
            elif sub == "closure:recovered":
                attributed = "closure"
            else:
                attributed = "entry"
            evid = f"{grade} {owner}；见 fixtures/{tsv_name} 与 {tool_path}"
            out[addr] = dict(
                cls=cls,
                sub=sub,
                layer=f"L6-unknown-c-{group}",
                module="—",
                name=sym,
                attributed=attributed,
                evid=evid,
            )
    if len(out) != UNKNOWN_C_EXPECTED_COUNT:
        raise ValueError(
            f"unknown_c_entries: expected {UNKNOWN_C_EXPECTED_COUNT} unique addrs, got {len(out)}"
        )
    return out


def audit194_entries(starts, cov, previous):
    """逐地址加载六组 194 候选审计台账（fixtures/audit194_g*.tsv）。"""
    starts_set = set(starts)
    allowed_cls = (CLS_STD, CLS_GDX, CLS_OTHER)
    out = {}
    for group, tsv_name, tool_path in AUDIT194_GROUPS:
        path = os.path.join(ROOT, "fixtures", tsv_name)
        rows = read_tsv(path, need_hex_first=False)
        if not rows:
            raise ValueError(f"{tsv_name}: empty audit194 ledger")
        for row in rows:
            addr = int(row["addr"], 16)
            if addr not in starts_set:
                raise ValueError(f"{tsv_name} {addr:#x}: not in Ghidra starts")
            if addr in cov or addr in previous or addr in T93_MANUAL_NA or addr in out:
                raise ValueError(f"{tsv_name} {addr:#x}: address collision")
            if row.get("verdict") != "resolved":
                raise ValueError(f"{tsv_name} {addr:#x}: verdict={row.get('verdict')!r} != 'resolved'")
            cls = row.get("proposed_cls", "")
            sub = row.get("proposed_sub", "").strip()
            grade = row.get("evidence_grade", "").strip()
            sym = row.get("concrete_symbol", "").strip()
            owner = row.get("owner_or_caller", "").strip()
            idx = row.get("idx", "").strip()
            if cls not in allowed_cls:
                raise ValueError(f"{tsv_name} {addr:#x}: disallowed proposed_cls={cls!r}")
            if not sub or not sym or grade not in ("逐位", "观测"):
                raise ValueError(f"{tsv_name} {addr:#x}: invalid sub/symbol/grade")
            for field in (cls, sub, sym, owner, idx):
                if "\t" in field or "\n" in field or "\r" in field:
                    raise ValueError(f"{tsv_name} {addr:#x}: control char in field")
            evid = f"{grade} #{idx} {owner}；见 fixtures/{tsv_name} 与 {tool_path}"
            out[addr] = dict(
                cls=cls,
                sub=sub,
                layer=f"L6-audit194-{group}",
                module="—",
                name=sym,
                attributed="fragment" if sub.startswith("dup:") else "entry",
                evid=evid,
            )
    if len(out) != AUDIT194_EXPECTED_COUNT:
        raise ValueError(f"audit194_entries: expected {AUDIT194_EXPECTED_COUNT} unique addrs, got {len(out)}")
    return out


def diagnostic_entries(ctx, starts, cov, previous):
    """按错误接口和原版输出核对。宏生成的格式化器不增加业务方法。"""
    tables = diagnostic_sites.error_tables(ctx)
    slots = diagnostic_sites.error_slots(ctx, tables)
    out = {}

    def put(pc, cls, sub, name, note, module="—"):
        if pc not in starts or pc in cov or pc in previous or pc in out:
            raise ValueError(f'{pc:#x}: diagnostic entry collision')
        out[pc] = dict(cls=cls, sub=sub, layer="L6-diagnostic", module=module,
                       name=name, attributed="entry",
                       evid=f"观测 {note}。见 tools/diagnostic_sites.py")

    for pc, (role, refs) in diagnostic_sites.exclusive(ctx, slots).items():
        put(pc, CLS_STD, "spec-error", "core::error::Error " + role,
            f"Error 表槽 {refs}，完整 FDE 与执行结果吻合。角色按槽位推断，可能跨类型共址")
    kinds = {"std": (CLS_STD, "spec-fmt"), "third": (CLS_OTHER, "third-party"),
             "derive": (CLS_OTHER, "macro-derive")}
    for pc, (kind, name, note) in diagnostic_sites.formatters(ctx).items():
        module = "src/function_token.rs" if kind == "derive" else "—"
        put(pc, *kinds[kind], name, note, module)
    return out


def rng_entries(ctx, starts, cov, previous):
    """以 FDE 为界核对 rand 的两个入口。0x47f700 的 Ghidra 段包含下一段的字符串。"""
    calls, rips, _ = ctx.index()
    slots = (0x9bb290, 0x9bbe90, 0x9bbe98, 0x9bbea0)
    if (tuple(ctx.rel.get(x) for x in slots) != (0x750180, 0x750700, 0x751610, 0x750270)
            or ctx.rel.get(0x9bac98) != 0x3c2530 or 0x3c30c1 not in rips[0x9bac98]):
        raise ValueError("线程随机源 GOT 或阳性对照不符")
    cases = {
        0x47f400: (0x47f4c4, 3, "rand 线程取一个 u32",
                   ((0x47f404,), (0x47f421,), (0x47f45d,), (0x47f46e,))),
        0x47f700: (0x47f805, 28, "rand BlockRng::next_u64",
                   ((), (0x47f73a, 0x47f77d), (0x47f76e, 0x47f7b1), (0x47f7c2, 0x47f7eb))),
    }
    out = {}
    for addr, (end, count, title, expected) in cases.items():
        if addr not in starts or addr in cov or addr in previous:
            raise ValueError(f"{addr:#x} 线程随机源与现有入口冲突")
        sites = tuple(tuple(pc for pc in rips[s] if addr <= pc < end) for s in slots)
        if (ctx.fde_extent(addr) != (addr, end) or len(calls[addr]) != count or sites != expected):
            raise ValueError(f"{addr:#x} 线程随机源边界或调用点不符")
        out[addr] = dict(
            cls=CLS_OTHER, sub="third-party", layer="L6-rng", module="—", name=title,
            attributed="entry",
            evid=(f"观测 FDE 止于 {end:#x}，{count} 处直接调用。共享 0x751610 四块生成和 "
                  "0x750270 重新播种，交错取数与跨块验证见 tools/random_stream_oracle.py"))
    return out


def classdb_entries(ctx, starts, cov, previous):
    """Godot 注册、方法包装和占位实例报错。包装体不增加手写方法数。"""
    rows = list(classdb_sites.sites(ctx))
    if classdb_sites.render(rows) != classdb_sites.OUT.read_text():
        raise ValueError("ClassDB 入口与当前二进制不符")
    modules = {k: name for _, k, role, name, _, _ in rows if role == "placeholder"}
    modules["PlayerShowcase"] = "player_showcase"
    out = {}

    def put(pc, owner, role, title, note):
        if pc not in starts or pc in cov or pc in previous or pc in out:
            raise ValueError("ClassDB 入口不存在或重复覆盖 %#x" % pc)
        out[pc] = dict(cls=CLS_GDX, sub="classdb:" + role, layer="L6-classdb",
                       module="src/%s.rs" % modules[owner], name=title,
                       attributed="entry", evid="观测 " + note + "。见 tools/classdb_sites.py")

    for a, k, kind, name, dest, reg in rows:
        lo, hi = ctx.fde_extent(a)
        if kind == "placeholder":
            label, detail = k + " 占位实例报错", "类全名与格式串 %#x，调用槽 0x9ba698" % dest
        else:
            label = "%s::%s [%s]" % (k, name, kind)
            detail = "%s，派发 %#x" % (label, dest)
            if reg:
                detail += "，由 %#x 注册" % reg
        put(a, k, kind, label, "FDE %#x..%#x，%s" % (lo, hi, detail))
        members = starts[bisect.bisect_right(starts, lo):bisect.bisect_left(starts, hi)]
        if members:
            if (lo, hi, members) != (0x4efc80, 0x4efd70, [0x4efc81]):
                raise ValueError("ClassDB 出现额外切段")
            put(members[0], k, "fragment", "", "0x4efc80 的 push rbx 之后一字节，注册指针指向 FDE 开头")

    for reg, owner in classdb_sites.REGISTRARS.items():
        if reg in (0x5005b0, 0x500810):  # C-23 保留两行原裁决
            continue
        names = [name for _, _, kind, name, _, pc in rows if pc == reg and kind == "ptrcall"]
        put(reg, owner, "register", owner + " 注册器", "原版执行注册 " + ", ".join(names))
    return out


def panic_entries(ctx, starts, cov, android):
    calls, rips, _ = ctx.index()
    vt, body, once = 0x95e660, 0x4b8fe0, 0x4d8960
    parent = "backtracer::Backtracer::install_panic_log_hook"
    closure = android["0x4bf058"]
    if (len(closure) != 1 or closure[0]["form"] != "closure"
            or closure[0]["src_fn_group"] != parent
            or set(calls[0x4b8bd0]) != {0x3a2e4f} or 0x4b8e00 not in rips[vt]
            or [ctx.rel.get(vt + n) for n in (0, 24, 32, 40)] != [0x4da060, once, body, body]
            or ctx.elf.read(vt + 8, 16) != struct.pack("<QQ", 16, 8)
            or ctx.rel.get(0x9bb910) != 0x44e6f0 or 0x4b91d2 not in rips[0x9bb910]
            or set(calls[body]) != {0x4d897c}):
        raise ValueError("panic 钩子、闭包或版本调用有变")
    targets = set(calls) | set(ctx.rel.values())
    result = {}
    for pc, role, fragments in ((body, "closure-in-fn", [body]), (once, "vtable-shim", [once, 0x4d899c])):
        lo, hi = ctx.fde_extent(pc)
        if lo != pc or [a for a in starts if lo <= a < hi] != fragments:
            raise ValueError(f"{pc:#x} panic 钩子 FDE 切段变化")
        for addr in fragments:
            if addr in cov or (addr != pc and addr in targets):
                raise ValueError(f"{addr:#x} panic 钩子与其它入口冲突")
            name = parent + "::{closure#0}" + ("::call_once::{shim:vtable#0}" if pc == once else "")
            result[addr] = dict(
                cls=CLS_OTHER, sub=role if addr == pc else "dup:ghidra-split",
                layer="L6-panic", name=name, module="src/backtracer.rs", attributed="callback",
                evid=(f"观测 0x95e660 捕获旧钩子，{role} 位于 [{lo:#x},{hi:#x})，"
                      "Android 表 0x85ad38。见 tools/panic_hook_oracle.py"))
    return result


def parser_entries(ctx, starts, cov):
    parser_sites.validate(ctx)
    if cov[parser_sites.NEW]["bucket"] != "F1":
        raise ValueError("分词器的调用方发生变化")
    examples = parser_sites.examples()
    visits = collections.Counter(pc for case in examples
                                 for pc in parser_sites.expected_sites(len(case["matched"])))
    out = {}
    for addr, name in parser_sites.NAMES.items():
        if addr not in starts or addr in cov:
            raise ValueError(f"{addr:#x} 分词特化与现有入口冲突")
        if addr == parser_sites.COLLECT:
            cls, sub = CLS_STD, "spec-from-iter"
        elif addr == parser_sites.NEXT:
            cls, sub = CLS_STD, "spec-next"
        else:
            cls, sub = CLS_OTHER, "drop-glue"
        sites = parser_sites.SITES[addr]
        counts = " / ".join(f"{pc:#x}×{visits[pc]}" for pc in sites)
        out[addr] = dict(
            cls=cls, sub=sub, layer="L6-parser", module="—", name=name, attributed="entry",
            evid=(f"观测 MathFunction::new 内 {len(examples)} 条表达式，Linux {counts}。"
                  "八个 Mac 具名实例、Linux 与 Android 调用顺序见 tools/macos_parser.py"))
    return out


def turn_entries(ctx, starts, cov, rows):
    turn_sites.validate(ctx, rows)
    out = {}
    for addr, name in turn_sites.NAMES.items():
        if addr not in starts or addr in cov:
            raise ValueError(f"{addr:#x} 轮次初始化特化入口冲突")
        records = [r for r in rows if int(r["linux"], 16) == addr]
        for record in records:
            caller = int(record["caller"], 16)
            if caller != turn_sites.INSERT and cov[caller]["bucket"] != "F1":
                raise ValueError(f"{addr:#x} 轮次初始化调用方")
        visits = sum(int(r["linux_visits"]) for r in records)
        roles = " / ".join(r["role"] for r in records)
        out[addr] = dict(
            cls=CLS_STD, sub="spec-from-iter" if addr == turn_sites.COLLECT else "spec-hash",
            layer="L6-turn", module="—", name=name, attributed="entry",
            evid=(f"观测 {roles}。Linux 直接调用或 GOT 调用共 {visits} 次，"
                  "Mac 具名实例与两份 ELF 的返回值检查见 tools/turn_initialization_oracle.py"))
    return out


def cyclic_entries(ctx, starts, cov, rows):
    cyclic_sites.validate(ctx, rows)
    out = {}
    for addr, (arm, size, _) in cyclic_sites.LINKS.items():
        if addr not in starts or ((addr in cov) != (addr in cyclic_sites.LOCATION)):
            raise ValueError(f"{addr:#x} Rc 构造入口与 Location 表不符")
        if addr in cov:
            if cov[addr]["bucket"] != "F3":
                raise ValueError(f"{addr:#x} Rc 构造入口与手写函数冲突")
            continue
        records = [r for r in rows if int(r["linux"], 16) == addr]
        owners = list(dict.fromkeys(r["owner"].split("/")[0] for r in records))
        evidence = "、".join(r["site"] for r in records)
        out[addr] = dict(
            cls=CLS_STD, sub="spec-rc", layer="L6-cyclic", module="—",
            name="alloc::rc::Rc<T,A>::new_cyclic_in", attributed="entry",
            evid=(f"观测 Linux 调用 {evidence}，首次分配 {size} B，与 Android {arm:#x} 一致。"
                  f"Mac 具名闭包所属类型 {'、'.join(owners)}。见 fixtures/cyclic_sites.tsv"))
    return out


def contact_entries(ctx, starts, cov, rows):
    contact_sites.validate(ctx, rows)
    parent = cov[contact_sites.PARENT]
    if parent["bucket"] != "F1" or not parent["name"].endswith("::calculate_shot_results"):
        raise ValueError("目标扫描入口不符")
    out = {}
    for row in rows:
        addr = int(row["linux"], 16)
        if addr not in starts or addr in cov:
            raise ValueError(f"{addr:#x} 命中特化入口冲突")
        sort = addr in contact_sites.SORT
        role = "GraphwarShotCalculator::remove_duplicate_hits 排序" if sort else "目标去重所用的共享哈希操作"
        out[addr] = dict(
            cls=CLS_STD, sub="spec-sort" if sort else "spec-hash", layer="L6-contact",
            module="—", name=row["symbol"], attributed="entry",
            evid=(f"观测 {role}。26 组输入在 Linux 和 Mac 各切片分别访问 {row['contact_visits']} 次。"
                  "名称据 Mac 符号和调用路径指认，见 fixtures/contact_sites.tsv"))
    return out


def retain_entries(ctx, starts, cov, rows):
    retain_sites.validate(ctx, rows)
    out = {}
    for address, (caller, parent, container) in retain_sites.SPECS.items():
        records = [r for r in rows if int(r["linux"], 16) == address]
        if (address not in starts or address in cov or cov[caller]["bucket"] != "F1"
                or parent.split("::")[0] not in cov[caller]["name"].split("::")):
            raise ValueError(f"{address:#x} retain 特化的调用方或入口不符")
        predicate = records[0]["wrapper"] == "predicate"
        sub = "spec-retain-predicate" if predicate else "spec-retain"
        name = f"{container}::retain::<{parent}>" + ("::{closure#0}" if predicate else "")
        sites = " / ".join(r["site"] for r in records)
        count = sum(int(r["linux_visits"]) for r in records)
        out[address] = dict(
            cls=CLS_STD, sub=sub, layer="L6-retain", module="—", name=name, attributed="entry",
            evid=(f"观测 Linux {sites} 共 {count} 次，Mac {records[0]['mac_slices']} 个切片"
                  f"具名闭包所属方法 {parent}。见 fixtures/retain_sites.tsv"))
    return out


def ownership_collector(ctx, rows):
    """Check every direct caller, including both inlined player lookups."""
    calls = ctx.index()[0]
    sites = [int(row["site"], 16) for row in rows]
    if (ctx.fde_extent(0x3bf230) != (0x3bf230, 0x3bf42a) or len(sites) != 59
            or sites != sorted(set(calls[0x3bf230])) or len(set(sites)) != len(sites)
            or set(calls[0x455660]) != {0x3e0577, 0x3e0832, 0x3e0ab5}):
        raise ValueError("归属表收集器调用点不全")
    types = {"GraphwarPlayerManager": "get_players_from_connection",
             "GraphwarSoldierManager": "get_soldiers_from_owner"}
    by_site = {}
    for row, site in zip(rows, sites):
        visits, populated = int(row["visits"]), int(row["nonempty"])
        if (types.get(row["owner"]) != row["method"] or int(row["caller"], 16) != ctx.fde_extent(site)[0]
                or visits < 1 or not 0 <= populated <= visits
                or (row["first_result"] != "—" and not populated)):
            raise ValueError(f"{site:#x} 调用区间、归属类型或返回记录不符")
        by_site[site] = row["owner"]
    if (collections.Counter(by_site.values()) != {"GraphwarPlayerManager": 26, "GraphwarSoldierManager": 33}
            or any(by_site[s] != "GraphwarPlayerManager" for s in (0x455306, 0x517118))
            or by_site[0x4556b3] != "GraphwarSoldierManager"):
        raise ValueError("收集器关联的查询方法不符")
    return dict(cls=CLS_STD, sub="spec-from-iter", layer="L6-collect",
                name="alloc::vec::spec_from_iter_nested::SpecFromIterNested::from_iter",
                module="—", attributed="entry",
                evid="观测 26 处按连接取玩家，33 处按玩家取士兵。Mac 两个具名实例共用入口。见 fixtures/owner_queries.tsv")


def callback_slots(ctx, rips, android, item):
    caller, vt, once, body = (int(item["linux_" + k], 16) for k in ("caller", "vt", "once", "body"))
    parent = "::".join(item[k] for k in ("module", "owner", "method"))
    lo, hi = ctx.fde_extent(caller)
    sites = [p for p in rips.get(vt, ()) if lo <= p < hi]
    if (lo != caller or not sites
            or (ctx.rel.get(vt + 24), ctx.rel.get(vt + 32)) != (once, body)
            or not all(ctx.fde_extent(pc)[0] == pc for pc in (once, body))
            or struct.unpack("<QQ", ctx.read(vt + 8, 16)) != (int(item["capture_bytes"]), 8)):
        raise ValueError(f"{vt:#x} 表引用、捕获布局或入口冲突")
    peers = android.get(item["android_body"], [])
    if len(peers) != 1 or peers[0]["form"] != "closure" or any(
            peers[0][k] != item[k] for k in ("module", "owner", "method")):
        raise ValueError(f"{body:#x} Android 闭包符号不符")
    pairs = peers[0]["linux_pair"].removeprefix("K-join:").split(";")
    return parent, caller, vt, once, body, sites, pairs


def drawer_entries(ctx, starts, cov, android, entries):
    """Two Plane handlers and six EntityDrawer refresh handlers each share code, not vtables."""
    _, rips, _ = ctx.index()
    out, previous = {}, {}
    for item in entries:
        parent, caller, vt, once, body, sites, pairs = callback_slots(ctx, rips, android, item)
        outer = android.get(item["android_caller"], [])
        if (len(sites) != 1 or sites[0] <= previous.get(caller, 0) or len(outer) != 1
                or outer[0]["form"] != "business" or outer[0]["src_fn_group"] != parent
                or (caller != 0x515320 and cov[caller]["name"].replace(".rs::", "::") != parent)):
            raise ValueError(f"{vt:#x} 订阅顺序或父方法不符")
        previous[caller] = sites[0]
        expected = {hex(pc) for pc in (once, body) if pc in cov}
        if set(pairs) != (expected or {"—(L空)"}):
            raise ValueError(f"{body:#x} 事件闭包位置键不符")
        for pc, sub in ((body, "closure-in-fn"), (once, "vtable-shim")):
            if pc in cov:
                if cov[pc]["name"].replace(".rs::", "::") != parent + "::{{closure}}":
                    raise ValueError(f"{pc:#x} 事件闭包与 527 冲突")
                continue
            if pc not in starts or pc in T93_MANUAL_NA:
                raise ValueError(f"{pc:#x} 事件入口不在可分类范围")
            info = (f'{caller:#x} {item["consumer"]} 引用 {vt:#x}，'
                    f'+24 消费入口 {once:#x}，+32 闭包体 {body:#x}')
            if pc in out:
                if out[pc]["sub"] != sub or pc not in (0x4b8210, 0x4d8e30, 0x4b4990, 0x4d8b00):
                    raise ValueError(f"{pc:#x} 意外的事件入口合并")
                out[pc]["evid"] += "；" + info
                continue
            name = parent + "::{{closure}}" + ("::call_once::{shim:vtable#0}" if pc == once else "")
            out[pc] = dict(cls=CLS_OTHER, sub=sub, layer="L6-drawer", name=name,
                           module="src/" + item["module"] + ".rs", attributed="callback",
                           evid="观测 见 fixtures/drawer_callbacks.tsv，" + info)
    if set(out) != {0x4b8210, 0x4b8010, 0x4d8e30, 0x4d94f0, 0x500470, 0x4fffb0, 0x4b4990, 0x4d8b00}:
        raise ValueError("绘制回调表外入口集合不符")
    return out


def weak_method_operand(ctx, body, pc, weak, arg):
    # For &str both the address and the length are forwarded. In all
    # three variants the remaining instructions clone the captured Weak,
    # load the method (RIP-relative, sometimes via GOT), then tail-call.
    prefix = {"-": b"", "&str": b"\x48\x89\xd1\x48\x89\xf2",
              "&GraphwarEvent": b"\x48\x89\xf2"}.get(arg)
    if prefix is None or ctx.read(body, len(prefix) + 3) != prefix + b"\x48\x8b\x3f":
        raise ValueError(f"{body:#x} 闭包参数不符")
    p = body + len(prefix) + 15
    op, disp, jmp, tail = struct.unpack("<3siBi", ctx.read(p, 12))
    method = p + 7 + disp
    if op == b"\x48\x8b\x35":
        method = ctx.rel.get(method)
    if (op not in (b"\x48\x8d\x35", b"\x48\x8b\x35") or jmp != 0xe9 or method != pc
            or p + 12 + tail != weak):
        raise ValueError(f"{body:#x} WeakCaller 目标或方法不符")


def subscriber_entries(ctx, starts, cov, android, entries):
    """Keep distinct registrations when two tables fold to identical code."""
    _, rips, _ = ctx.index()
    starts = set(starts)
    out, groups = {}, collections.defaultdict(list)
    with open(os.path.join(ROOT, "fixtures/server_connection_truth.jsonl"), encoding="utf-8") as f:
        server, = [r["subs"] for r in map(json.loads, f) if r.get("name") == "GraphwarServerConnectionHandler"]
    expected = [(label, hex(body)) for _, label, body in server]
    actual = [(label, item["linux_body"]) for item in entries if item["owner"] == "GraphwarServerConnectionHandler"
              for label in item["consumer"].split(",")]
    if actual != expected or len(entries) != 14 or len({r["linux_vt"] for r in entries}) != 14:
        raise ValueError("服务端订阅清单或表数不符")
    for item in entries:
        parent, caller, vt, once, body, sites, _ = callback_slots(ctx, rips, android, item)
        if item["capture_bytes"] != "8" or once in starts or (body in starts) != (body != 0x3dcb90):
            raise ValueError(f"{vt:#x} 回调边界变化")
        for addr in (once, body):
            if any(p in starts for p in range(addr + 1, ctx.fde_extent(addr)[1])):
                raise ValueError(f"{addr:#x} 回调内部分段变化")
        groups[body].append((item, parent, vt, once))
        if body == 0x3dcb90:
            if (item["target"] != "-" or item["linux_target"] != "-" or item["linux_weak"] != "0x3d22a0"
                    or any(ctx.read(p, 2) != op or p + 6 + struct.unpack("<i", ctx.read(p + 2, 4))[0] != 0x3d22a0
                           for p, op in ((body + 7, b"\x0f\x84"), (body + 17, b"\x0f\x85")))):
                raise ValueError("对局页回调的两条分支不符")
            continue
        method = int(item["linux_target"], 16)
        arg = item["argument"].replace("&graphwarrust::graphwar_event::GraphwarEvent", "&GraphwarEvent")
        weak_method_operand(ctx, body, method, int(item["linux_weak"], 16), arg)
        expected_name = "::".join(item[k] for k in ("module", "owner", "target"))
        if method in cov and cov[method]["name"].replace(".rs::", "::") != expected_name:
            raise ValueError(f"{method:#x} 方法名冲突")
        peer = android.get(item["android_target"], [])
        if len(peer) != 1 or peer[0]["src_fn_group"] != expected_name:
            raise ValueError(f"{method:#x} Android 方法不符")
    if {b: len(rows) for b, rows in groups.items() if len(rows) > 1} != {0x45ac70: 2, 0x3dcb90: 2}:
        raise ValueError("服务端与对局页共享关系不符")
    for body, rows in groups.items():
        item, parent, _, _ = rows[0]
        if len({(r["ordinal"], p, once) for r, p, _, once in rows}) != 1 or body in cov:
            raise ValueError(f"{body:#x} 共享方法或消费入口不符")
        if body not in starts:
            continue
        tables = "/".join(hex(v) for _, _, v, _ in rows)
        name = parent + "::" + "{closure#" + item["ordinal"] + "}"
        out[body] = dict(cls=CLS_OTHER, sub="closure-in-fn", layer="L6-subscriber", name=name,
                         module="src/" + item["module"] + ".rs", attributed="callback",
                         evid=(f"观测 表 {tables}，转到 {item['linux_weak']}，方法实参 {item['linux_target']} "
                               f"{item['target']}，见 fixtures/subscriber_slots.tsv"))
    return out


def manager_entries(ctx, starts, cov, android, entries):
    """Resolve the dispatcher's method operand separately from the two vtable slots."""
    import function_coverage as fc
    fc.validate_manager_callbacks(entries)
    _, rips, _ = ctx.index()
    out = {}
    start_set = set(starts)
    for item in entries:
        parent, caller, vt, once, body, sites, _ = callback_slots(ctx, rips, android, item)
        pc, weak = (int(item[k], 16) for k in ("linux_target", "linux_weak"))
        name = "::".join(item[k] for k in ("module", "owner", "target"))
        if (len(sites) != (2 if vt == 0x956d50 else 1) or pc not in cov
                or cov[pc]["name"].replace(".rs::", "::") != name):
            raise ValueError(f"{vt:#x} 订阅父函数或目标名冲突")
        weak_method_operand(ctx, body, pc, weak, "&GraphwarEvent" if item["takes_event"] == "1" else "-")
        for slot, role in ((body, "closure-in-fn"), (once, "vtable-shim")):
            lo, hi = ctx.fde_extent(slot)
            if (slot in start_set) != (slot == body or slot == 0x520020) or any(
                    addr in start_set for addr in range(lo + 1, hi)):
                raise ValueError(f"{slot:#x} 管理器回调的 Ghidra 边界变化")
            if slot not in start_set:
                continue
            if slot in cov or slot in out:
                raise ValueError(f"{slot:#x} 管理器回调与已知地址冲突")
            label = parent + "::" + "{closure#" + item["ordinal"] + "}"
            if slot == once:
                label += "::call_once::{shim:vtable#0}"
            out[slot] = dict(
                cls=CLS_OTHER, sub=role, layer="L6-manager", name=label,
                module="src/" + item["module"] + ".rs", attributed="callback",
                evid=(f"观测 表 {vt:#x}，注册 {caller:#x}，{role}，WeakCaller {weak:#x}，"
                      f"实参 {pc:#x} {item['target']}，见 fixtures/manager_callbacks.tsv"))
    return out


def weak_entries(ctx, starts, cov, android, entries):
    """A consumed closure may have multiple Ghidra fragments, or no start."""
    calls, rips, _ = ctx.index()
    targets = set(calls) | set(ctx.rel.values())
    with open(os.path.join(ROOT, "fixtures", "audio_control_truth.jsonl"), encoding="utf-8") as f:
        installed = json.loads(next(f))["callbacks"]
    if len(entries) != len(installed) or len(entries) != 4:
        raise ValueError("音频回调未覆盖四个槽")
    out = {}
    for n, (item, expected) in enumerate(zip(entries, installed)):
        parent, caller, vt, once, body, sites, _ = callback_slots(ctx, rips, android, item)
        if (parent != "graphwar_audio_control::GraphwarAudioControl::subscribe_to_events"
                or caller != 0x4bf550 or item["android_caller"] != "0x4c4964"
                or item["capture_bytes"] != "8" or item["ordinal"] != str(n)
                or [item["consumer"], hex(vt), hex(body)] != expected or len(sites) != 1):
            raise ValueError(f"{vt:#x} 音频回调与构造记录不符")
        for pc, role in ((body, "closure-in-fn"), (once, "vtable-shim")):
            lo, hi = ctx.fde_extent(pc)
            if (pc in starts) != (pc != 0x4d9480):
                raise ValueError(f"{pc:#x} 回调的 Ghidra 边界有变化")
            for addr in (s for s in starts if lo <= s < hi):
                if addr in cov or addr in out or (addr != pc and addr in targets):
                    raise ValueError(f"{addr:#x} 回调切段与已有入口冲突")
                sub = role if addr == pc else "dup:ghidra-split"
                name = parent + f"::{{closure#{n}}}" + ("::call_once::{shim:vtable#0}" if pc == once else "")
                out[addr] = dict(
                    cls=CLS_OTHER, sub=sub, layer="L6-weak", name=name,
                    module="src/" + item["module"] + ".rs", attributed="callback",
                    evid=(f"观测 {item['consumer']}，表 {vt:#x}，{role} 位于 [{lo:#x},{hi:#x})，"
                          "转到 0x3d1df0。见 fixtures/weak_callbacks.tsv"))
    return out


def replay_entries(ctx, starts, cov, android, entries):
    """update_replay_list is nested in the process range. Its button has two distinct code slots."""
    if len(entries) != 1:
        raise ValueError("回放按钮表应只有一行")
    item = entries[0]
    calls, rips, _ = ctx.index()
    parent, caller, vt, once, body, sites, pairs = callback_slots(ctx, rips, android, item)
    process = "graphwar_replay_control::GraphwarReplayScreenControl::process"
    outer = android.get(item["android_caller"], [])
    if (len(outer) != 1 or outer[0]["form"] != "business" or outer[0]["src_fn_group"] != process
            or cov.get(caller, {}).get("name", "").replace(".rs::", "::") != process
            or parent != process.removesuffix("process") + "update_replay_list"
            or (item["consumer"], item["ordinal"]) != ("PlayReplayButton", "0")
            or pairs != ["—(L空)"] or vt != 0x95f150 or sorted(sites) != [0x4c7cce, 0x4c8ebc]
            or set(calls.get(body, ())) != {0x4d9147}
            or ctx.fde_extent(0x4d9147)[0] != once):
        raise ValueError("回放列表闭包、安装点或消费入口不符")
    out = {}
    for pc, sub in ((body, "closure-in-fn"), (once, "vtable-shim")):
        if pc not in starts or pc in cov or pc in T93_MANUAL_NA:
            raise ValueError(f"{pc:#x} 回放入口与既有分类冲突")
        name = parent + "::{{closure}}" + ("::call_once::{shim:vtable#0}" if pc == once else "")
        out[pc] = dict(cls=CLS_OTHER, sub=sub, layer="L6-replay", name=name,
                       module="src/" + item["module"] + ".rs", attributed="callback",
                       evid="观测 0x4c7cce 安装 0x95f150，+24 消费入口 0x4d9140，"
                            "+32 点击体 0x4c69a0。见 fixtures/replay_callback.tsv")
    return out


def button_entries(ctx, starts, cov, android, entries):
    """Check the original local table references and exclude only out-of-ledger FnOnce shims."""
    _, rips, _ = ctx.index()
    out, outside = {}, set()
    for item in entries:
        parent, caller, vt, once, body, _, pairs = callback_slots(ctx, rips, android, item)
        if hex(body) not in pairs or (once in cov and hex(once) not in pairs):
            raise ValueError(f"{body:#x} Android 行号对照不符")
        if body not in cov or any(cov[pc]["name"].replace(".rs::", "::") != parent + "::{{closure}}"
                                  for pc in (body, once) if pc in cov):
            raise ValueError(f"{body:#x} 闭包与 527 指认冲突")
        if once in cov:
            continue
        if once not in starts:
            outside.add(once)
            continue
        if once in T93_MANUAL_NA:
            raise ValueError(f"{once:#x} 已有其它排除证据")
        info = (f'观测 {caller:#x} 引用 {vt:#x}，+24 消费入口，+32 闭包体 {body:#x}，'
                f'{item["consumer"]}，跨构建槽见 fixtures/button_callbacks.tsv')
        out[once] = dict(cls=CLS_OTHER, sub="vtable-shim", layer="L6-once",
                         module="src/" + item["module"] + ".rs",
                         name=parent + "::{closure#" + item["ordinal"] + "}::call_once::{shim:vtable#0}",
                         attributed="callback", evid=info)
    if len(out) != 3 or outside != {0x4d97d0, 0x4d90e0}:
        raise ValueError("表外 FnOnce 或非 Ghidra 入口数不符")
    return out


def campaign_entries(ctx, starts, cov, android, groups):
    """Use the actual vtable references and named peers. No region propagation."""
    calls, rips, _ = ctx.index()
    sites = collections.defaultdict(set)
    for slot, target in ctx.rel.items():
        if hex(target) in groups:
            sites[target].update(rips.get(slot - 32, ()))
    out = {}
    for addr, group in groups.items():
        pc, item = int(addr, 16), group[0]
        ordinary = item["level"] == "default"
        if ordinary:
            module, owner, method = "graphwar_level_generator", "GraphwarLevelGenerator", "generate_level"
        else:
            module, owner = "graphwar_level_manager", "GraphwarLevelManager"
            method = "setup_level_" + item["symbol_level"]
        key = module + ".rs::" + owner + "::" + method + "::{{closure}}"
        peers = android[item["android"]]
        if len(peers) != 1 or any(peers[0][k] != value for k, value in (
                ("module", module), ("owner", owner), ("method", method),
                ("form", "closure"))):
            raise ValueError(f"{addr} Android 闭包符号不符")
        if pc not in starts or len(sites[pc]) != len(group):
            raise ValueError(f"{addr} 闭包入口或调用方数量不符")
        for row in group:
            call = int(row["linux_call"], 16)
            if call not in calls[0x466d20] or sum(0 < call - p <= 64 for p in sites[pc]) != 1:
                raise ValueError(f"{addr} 生成器调用点或 vtable 引用不符")
        if pc in cov:
            if cov[pc]["name"] != key or peers[0]["linux_pair"] != "K-join:" + addr:
                raise ValueError(f"{addr} 关卡闭包与 527 或原版行号不符")
            continue
        size = 30 if ordinary else 3 if item["role"] == "layout" else 24
        if (pc in T93_MANUAL_NA or ctx.fde_extent(pc) != (pc, pc + size)
                or peers[0]["game_loc"] != "0" or peers[0]["subclass"] != "closure-in-fn"):
            raise ValueError(f"{addr} 表外闭包边界或行号不符")
        levels = ",".join(r["level"] for r in group)
        evidence = (f'观测 0x466d20 的 {item["role"]}，关卡 {levels}，'
                    f'Android {item["android"]}，具名槽见 fixtures/campaign_callbacks.tsv')
        out[pc] = dict(cls=CLS_OTHER, sub="closure-in-fn", layer="L6-callback",
                       module="src/" + module + ".rs", name=key, attributed="callback", evid=evidence)
    if len(out) != 6:
        raise ValueError("表外关卡闭包数量不符")
    return out


def build_all(verbose=True, use_manual=True, use_entries=True, cache_path=None):
    ctx, starts, data = build_index(verbose=verbose, cache_path=cache_path)
    funcs = data["funcs"]
    callers = {k: v for k, v in data["callers"].items()}
    direct_caller_fns = data.get("direct_caller_fns", {})
    indirect_call_sites = data.get("indirect_call_sites", {})
    indirect_caller_fns = data.get("indirect_caller_fns", {})
    legacy_callers = data.get("legacy_callers", {})
    idx = data["targets"]
    bnd = read_boundary()
    cov = {int(r["addr"], 16): r for r in read_cov()}
    size_freq = collections.Counter(f["size"] for f in funcs.values())
    # 每个函数的 .rela.dyn 表槽数
    rev = collections.defaultdict(list)
    for slot, tgt in ctx.rel.items():
        rev[tgt].append(slot)
    for s, f in funcs.items():
        f["slots"] = rev.get(s, [])
    # 共享 Location（判 G4 用；T82 口径：同一 Location 被 ≥2 条**无名**行共享）
    owners = collections.defaultdict(set)
    for s, f in funcs.items():
        nm = (cov.get(s) or {}).get("name_src") or ""
        if nm.startswith("v2"):
            continue
        for t in f["rips"]:
            k = idx.get(t)
            if k and k[0] == "loc" and k[1].startswith("src/"):
                L = any_location(ctx, t)
                if L:
                    owners["%s:%d:%d" % L].add(s)
    shared = {loc for loc, ss in owners.items() if len(ss) >= 2}
    if verbose:
        print("体积上限 %#x；有 .rela.dyn 表槽的函数 %d；共享 Location 组 %d"
              % (VOL_CAP, sum(1 for f in funcs.values() if f["slots"]), len(shared)))
    rows = []
    for s in starts:
        f = funcs[s]
        r = classify(ctx, s, f, callers, bnd, cov, idx, size_freq, shared)
        name = (cov.get(s) or {}).get("name") or ""
        b = bnd.get(s) or {}
        rows.append(dict(
            addr="%#x" % s, name=name, size="%#x" % f["size"],
            size_fde=("%#x" % f["size_fde"]) if f["size_fde"] else "—",
            module=b.get("loc_main_file") or "—",
            attributed=("hard" if s in bnd else "—"),
            cls=r["cls"], sub=r["sub"], layer=r["layer"], evid=r["evid"],
            callers=len(callers.get(s, ())),
            caller_fns=len(direct_caller_fns.get(s, ())),
            indirect_callers=len(indirect_call_sites.get(s, ())),
            indirect_caller_fns=len(indirect_caller_fns.get(s, ())),
            callers_legacy=len(legacy_callers.get(s, ())),
            slots=len(f["slots"]),
        ))
    apply_region_prior(rows, verbose=verbose)      # 先补布局局部性（强于邻居投票）
    apply_propagation(rows, data, verbose=verbose)
    if use_entries:
        checked = observed_entries(ctx, starts, cov)
        for row in rows:
            hit = checked.get(int(row["addr"], 16))
            if hit:
                if hit["layer"].startswith(fde_review.PREFIX):
                    fde_review.check_initial(row, hit)
                row.update(hit)
        if verbose:
            print("L6 入口及分段（不含 527）", dict(collections.Counter(r["sub"] for r in checked.values())))
    if use_manual:
        apply_manual(rows, verbose=verbose)        # **最后一步**：T93 人工裁决（改判面恰好 49 行）
    return ctx, starts, data, rows


# ---------------------------------------------------------------------------
# 第四层：调用图**族**扩散（推断层；与 `docs/02` §10 的 885 同一套规则，标签换成"族"）
# ---------------------------------------------------------------------------
PROP_ROUNDS = 3
PROP_MIN_EDGES = 2
PROP_MAJORITY = 2.0 / 3.0

HARD_LAYERS = ("L1-location", "L1-ledger", "L2-struct", "L3-str")
FAMILY_CLS = {"std": CLS_STD, "gdext": CLS_GDX, "third": CLS_OTHER, "game": CLS_REAL}


def family_of(r):
    """同一 FDE 的切段没有独立投票权。"""
    if r["sub"].startswith("dup:"):
        return None
    return {CLS_IMPL: "game", CLS_REAL: "game", CLS_STD: "std",
            CLS_GDX: "gdext", CLS_OTHER: "third"}.get(r["cls"])


def _adjacency(data):
    """func -> 邻居集合（直接调用边，双向）。"""
    funcs = data["funcs"]
    nbr = collections.defaultdict(set)
    for tgt, cs in data["callers"].items():
        for c in cs:
            if tgt in funcs and c in funcs:
                nbr[c].add(tgt)
                nbr[tgt].add(c)
    return nbr


def propagate(data, seeds, rounds=PROP_ROUNDS, min_edges=PROP_MIN_EDGES,
              majority=PROP_MAJORITY):
    """`seeds`: addr -> label。返回 (label, origin)，origin ∈ {seed, inferred}。"""
    nbr = _adjacency(data)
    label = dict(seeds)
    origin = {a: "seed" for a in label}
    for _rnd in range(rounds):
        newly = 0
        for a in list(nbr.keys()):
            if a in label:
                continue
            votes = collections.Counter(label[n] for n in nbr[a] if n in label)
            if not votes:
                continue
            tot = sum(votes.values())
            mod, v = votes.most_common(1)[0]
            if tot >= min_edges and v / tot >= majority:
                label[a] = mod
                origin[a] = "inferred"
                newly += 1
        if not newly:
            break
    return label, origin


def apply_propagation(rows, data, verbose=True):
    """把硬证据得到的**族**标签沿调用图扩散；只给 `unknown` 行补类，`layer` 记 `L4-prop`。"""
    seeds = {}
    for r in rows:
        if r["layer"] in HARD_LAYERS + ("L5-region",):
            fam = family_of(r)
            if fam:
                seeds[int(r["addr"], 16)] = fam
    label, origin = propagate(data, seeds)
    n_seed = sum(1 for o in origin.values() if o == "seed")
    filled = collections.Counter()
    for r in rows:
        if r["cls"] != CLS_UNK or r["layer"] == "L1-ledger":
            continue
        fam = label.get(int(r["addr"], 16))
        if not fam:
            continue
        r["cls"] = FAMILY_CLS[fam]
        r["sub"] = "prop:" + fam
        r["layer"] = "L4-prop"
        r["evid"] = ("调用图 3 轮扩散（规则同 docs/02 §10：≥%d 条已标注邻居边且同一族占 ≥%.0f%%）"
                     " ⇒ 推断为 %s；**这是推断，不是观测**" % (PROP_MIN_EDGES, PROP_MAJORITY * 100, fam))
        filled[fam] += 1
    if verbose:
        print("\n=== L4 调用图族扩散（推断层）===")
        print("  种子（硬证据）%d；扩散后共标注 %d（推断 %d）"
              % (n_seed, len(label), len(label) - n_seed))
        for k, v in filled.most_common():
            print("    补 %-6s %5d 条" % (k, v))
    return label, origin


REGION = 0x10000          # 64 KiB：链接器按编译单元/库排布，同 region 的族高度一致
REGION_MIN = 6            # region 内至少 6 条硬证据
REGION_MAJORITY = 0.85    # 且同族占比 ≥85%


def apply_region_prior(rows, verbose=True):
    """**L5 布局局部性（推断）**：链接器把同一 crate/编译单元的代码连续排布。

    先用**硬证据**的族给每个 64 KiB region 投票；region 内硬证据 ≥REGION_MIN 条且同一族
    ≥REGION_MAJORITY 时，把该 region 仍未定的函数判为该族（`layer=L5-region`）。
    这条规则**是可错推断**：足以否掉"把 openh264 的 C++ 函数当成游戏代码"这类传播误判
    （抽样复核第一轮就抓到了 29/70 条这样的误判）。
    """
    votes = collections.defaultdict(collections.Counter)
    for r in rows:
        if r["layer"] in HARD_LAYERS:
            fam = family_of(r)
            if fam:
                votes[int(r["addr"], 16) // REGION][fam] += 1
    good = {}
    for reg, c in votes.items():
        tot = sum(c.values())
        fam, v = c.most_common(1)[0]
        if tot >= REGION_MIN and v / tot >= REGION_MAJORITY:
            good[reg] = (fam, v, tot)
    filled = collections.Counter()
    for r in rows:
        reg = int(r["addr"], 16) // REGION
        g = good.get(reg)
        if not g:
            continue
        fam, v, tot = g
        now = family_of(r) if r["cls"] != CLS_UNK else None
        if now is not None and now == fam:
            continue                       # 已一致
        if r["layer"] in ("L1-location", "L1-ledger"):
            continue                       # **硬证据优先于布局推断**，不许被 region 覆盖
        if now is not None and r["layer"] in HARD_LAYERS:
            continue                       # L2/L3 已判族时保留。仅有弱串的 unknown 仍可补全。
        r["cls"] = FAMILY_CLS[fam]
        r["sub"] = "region:" + fam
        r["layer"] = "L5-region"
        r["evid"] = ("布局局部性推断：region %#x 内硬证据 %d 条里 %d 条是 %s（≥%.0f%%）"
                     " ⇒ 该 region 的未定函数判 %s；**是推断不是观测**"
                     % (reg * REGION, tot, v, fam, REGION_MAJORITY * 100, fam))
        filled[fam] += 1
    if verbose:
        print("\n=== L5 布局局部性（推断层）===")
        print("  可用 region %d 个（硬证据 ≥%d 条且同族 ≥%.0f%%）"
              % (len(good), REGION_MIN, REGION_MAJORITY * 100))
        for k, v in filled.most_common():
            print("    补 %-6s %5d 条" % (k, v))
    return good


def module_propagation(data, bnd, verbose=True):
    """**527 vs 885 的复算**：种子 = 527 条硬归属（模块 = `boundary_audit` 的 loc_main_file），
    规则与 `tools/propagate.py` 一致（3 轮 / ≥2 条已标注邻居 / ≥2/3 多数）。"""
    seeds = {}
    for a, r in bnd.items():
        mod = (r.get("loc_main_file") or "").replace("src/", "")
        if mod:
            seeds[a] = mod
    label, origin = propagate(data, seeds)
    obs = sum(1 for o in origin.values() if o == "seed")
    inf = len(label) - obs
    if verbose:
        print("\n=== 527 vs 885 复算（同一套扩散规则，种子换成今天的 527）===")
        print("  种子（观测/硬归属）%d ⇒ 3 轮扩散后累计 %d（推断 %d）"
              % (obs, len(label), inf))
        per = collections.Counter(label.values())
        print("  模块数 %d；按合计前 8：" % len(per))
        for m, v in per.most_common(8):
            o = sum(1 for a, x in label.items() if x == m and origin[a] == "seed")
            print("    %-42s 观测 %3d + 推断 %3d = %3d" % (m, o, v - o, v))
    return label, origin


LEGACY_GLOBAL_COLS = ["addr", "name", "size", "size_fde", "module", "attributed",
                      "cls", "sub", "layer", "callers", "slots", "evid"]
GLOBAL_COLS = ["addr", "name", "size", "size_fde", "module", "attributed",
               "cls", "sub", "layer",
               "callers", "caller_fns", "indirect_callers", "indirect_caller_fns",
               "callers_legacy", "slots", "evid"]


def write_tsv(rows, path=OUT):
    cols = GLOBAL_COLS
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("# global_triage.tsv —— 由 tools/global_triage.py 生成，**不要手改**\n")
        fh.write("# 一行 = 一个 Linux Ghidra 起点。real-missing 是游戏逻辑候选，不代表确认缺失的源码函数。计数单位见 docs/00-status.md §2.1。\n")
        fh.write("# 重算：.reference/venv/bin/python tools/global_triage.py\n")
        fh.write("# 地址口径 = ELF vaddr（RVA）；size = funcstart 分区，size_fde = .eh_frame 范围（非 FDE 起点为 —）\n")
        fh.write("# 调用统计口径（A3，cache v%d）：callers = 直接 `call rel32` 调用点数（不含自递归；按真实可执行 FDE/no-FDE 代码单元与精确目标归属统计，排除 .plt/__lcxx_override/函数间隙/缺漏 FDE/指令错位）；\n"
                 "#   caller_fns = 去重直接调用函数数；indirect_callers = 经 `.rela.dyn`/GOT 槽的间接 `call/jmp qword ptr [rip+disp]` 调用点数（不含自递归）；\n"
                 "#   indirect_caller_fns = 去重间接调用函数数；callers_legacy = 修复前 `bisect_right(starts, tgt)-1` 直接调用点数（仅保留追溯，不进分类）。\n"
                 % INDEX_CACHE_VERSION)
        fh.write("# L1-ledger 取自当前 527 排除台账。L6-entry / L6-fde 核对独立入口并归并分段，见 global_triage_entries.tsv。\n")
        fh.write("# L6-register 为实测的 Godot 方法注册，见 room_entries.jsonl。\n")
        fh.write("# L6-startup 为进程参数收集、clap 派生、目录取址共用的 reqwest 和空白裁切，见 tools/startup_sites.py。\n")
        fh.write("# L6-codec 为 serde 派生、serde_json 特化与 FDE 内切段，见 enum_codecs.jsonl。\n")
        fh.write("# L6-diagnostic 为错误接口与原版诊断输出使用的格式化器，见 tools/diagnostic_sites.py。\n")
        fh.write("# L6-rng 为线程随机源的 u32、u64 取数入口，见 tools/random_stream_oracle.py。\n")
        fh.write("# L6-classdb 为方法注册、虚方法包装、占位实例报错及切段，见 classdb_bindings.tsv。\n")
        fh.write("# L6-collect 为归属查询、活动窗口、已绘制线条、战役靶子和当前玩家编号的收集器，来源见各行证据。\n")
        fh.write("# L6-cyclic 为 Rc::new_cyclic_in 的 13 个表外特化，见 cyclic_sites.tsv。\n")
        fh.write("# L6-retain 为容器特化或逐元素谓词适配器，见 retain_sites.tsv。\n")
        fh.write("# L6-contact 为目标扫描所用的排序和哈希函数，见 contact_sites.tsv。\n")
        fh.write("# L6-panic 为已安装的 panic 回调和按值调用入口，见 tools/panic_hook_oracle.py。\n")
        fh.write("# L6-parser 为正则分词时的收集、迭代与释放，见 tools/macos_parser.py。\n")
        fh.write("# L6-turn 为玩家表取键和 TurnHolder 的哈希表操作，见 turn_sites.tsv。\n")
        fh.write("# L6-media 为根节点、视频写入器析构、Rc 特化与 FDE 内切段，见 tools/media_drop_sites.py。\n")
        fh.write("# L6-time 为 TimeProbe 析构副本，0x501d50 已单列，见 tools/time_probe_sites.py。\n")
        fh.write("# L6-mutation 为 FunctionToken 的 Splice 收集与析构，见 tools/function_mutation.py。\n")
        fh.write("# L6-socket 为连接、封禁及共用 u32 映射的哈希表特化，见 tools/server_table_sites.py。\n")
        fh.write("# L6-grid 为路径已见格和结果表的两份插入特化，见 tools/path_grid_oracle.py。\n")
        fh.write("# L6-ban 为封禁地址集合的查询和键处理特化，见 tools/ban_sites.py。\n")
        fh.write("# L6-value 为位置、效果、队伍、生命表的共用或独立特化，见 tools/value_sites.py。\n")
        fh.write("# L6-subscriber 为服务端、房间来源按钮和玩家外观按钮中的 11 个闭包，见 subscriber_slots.tsv。\n")
        fh.write("# L6-manager 为管理器的 46 条闭包体和 1 条消费入口，见 manager_callbacks.tsv。\n")
        fh.write("# L6-weak 为音频订阅的闭包、消费入口和内部分段，见 weak_callbacks.tsv。\n")
        fh.write("# L6-replay 为回放点击体和消费入口，见 replay_callback.tsv。\n")
        fh.write("# L6-drawer 为绘制事件的闭包体和消费适配入口，见 drawer_callbacks.tsv。\n")
        fh.write("# L6-once 为实测闭包表的消费入口，见 button_callbacks.tsv，按编译器适配入口单列。\n")
        fh.write("# L6-level-once 为关卡生成两个实参表的 +24 消费入口，见 level_shims.tsv，普通调用走 +32。\n")
        fh.write("# L6-callback 为原版调用实参确认的表外闭包，归入父方法，见 campaign_callbacks.tsv。\n")
        fh.write("# L6-audit194-g1..g6 为原 194 条 real-missing 候选的六组逐地址实证审计，见 fixtures/audit194_g*.tsv 与 docs/06-verification.md §226。\n")
        fh.write("# L6-unknown-b-{core,std,weak} 为 121 条跨台账/弱证据未知地址审计，见 fixtures/unknown_b_*.tsv 与 docs/06-verification.md §227。\n")
        fh.write("# L6-unknown-c-{mid,edge} 为 264 条边界/切段/无 FDE 未知地址审计，见 fixtures/unknown_c_*.tsv 与 docs/06-verification.md §227。\n")
        fh.write("# L6-v2-{task-b,c23,d12,d34,e13,e2,g13,g46} 为 Campaign v2 八组在分母实证定型层（仅 verdict=resolved；preclass 与分母外 FDE 不入表），见 fixtures/v2_task_*.tsv 与 docs/06-verification.md §228。\n")
        fh.write("# L6-v3-{b1,c134,c2,d,e-*,a3-errata} 为 Campaign v3 在分母实证定型与 A3 勘误层（仅 verdict=resolved/reclassify 与 34 条 A3 二进制实证勘误；121 条 unknown 与分母外 F1/F2 不入表），见 fixtures/v3_task_*.tsv 与 docs/06-verification.md §229。\n")
        fh.write(f"# L6-sites-* 按 FDE 和调用证据复核 {sum(fde_review.SIZES.values())} 个起点。"
                 f"其中 {len(fde_review.PRIOR)} 个覆盖 v3 旧名，保留原裁决。见 fixtures/fde_review.tsv。\n")
        fh.write("# L6-review-* 为 M6 的 Godot 余项与 v3 暂留的库入口复核，见 fixtures/entry_review.tsv 与 docs/06-verification.md §237。\n")
        fh.write("# L6-m6-{b,c,extra} 为 Teamwork 冻结样本复查及关联入口，见 fixtures/teamwork_followup.tsv 与 docs/06-verification.md §234。\n")
        fh.write("# layer=L1-t93 的 %d 行 = **T93 人工裁决**（本 crate 泛型单态化副本 / drop glue，源码层无独立 fn）；\n"
                 "#   证据 fixtures/gap_modcontainer.tsv + docs/06-verification.md (6-139、6-142.3)；表在 tools/global_triage.py::T93_MANUAL_NA\n"
                 % sum(r["layer"] == MANUAL_LAYER for r in rows))
        fh.write("\t".join(cols) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[c]) for c in cols) + "\n")
    return path


def stats(rows, verbose=True):
    c = collections.Counter(r["cls"] for r in rows)
    n = len(rows)
    if not verbose:
        return c
    print("\n=== 13,263 条全量分类 ===")
    tot = 0
    for k in CLASSES:
        v = c.get(k, 0)
        tot += v
        print("  %-14s %6d  %5.2f%%" % (k, v, 100.0 * v / n))
    print("  %-14s %6d" % ("合计", tot))
    # 分层计数
    lc = collections.Counter(r["layer"] for r in rows)
    print("\n=== 证据层 ===")
    for k, v in lc.most_common():
        print("  %-16s %6d" % (k, v))
    return c


# ---------------------------------------------------------------------------
# 控制组
# ---------------------------------------------------------------------------
def cmd_control(argv):
    ctx, starts, data = build_index(verbose=True)
    load_f3_label()
    funcs = data["funcs"]
    callers = data["callers"]
    idx = data["targets"]
    bnd = read_boundary()
    cov = {int(r["addr"], 16): r for r in read_cov()}
    size_freq = collections.Counter(f["size"] for f in funcs.values())
    rev = collections.defaultdict(list)
    for slot, tgt in ctx.rel.items():
        rev[tgt].append(slot)
    for s, f in funcs.items():
        f["slots"] = rev.get(s, [])
    from f3_triage import CTRL_STD, CTRL_GDEXT, CTRL_GDEXT_CLOSURE, CTRL_REAL, CTRL_REAL_EXTRA

    def judge(s, use_ledger=True):
        return classify(ctx, s, funcs[s], callers, bnd, cov, idx, size_freq, set(),
                        use_ledger=use_ledger)

    def ledger_moved(s):
        """控制组的期望是**当年**的台账状态；现在 bucket 变 F1/F2 ⇒ 已被落码，
        台账模式判 `implemented` 是**台账说得对**，不是判据错（与 D 组同一条豁免）。
        独立列（use_ledger=False）仍然照旧，那才是判据真正被检的地方。"""
        return (cov.get(s) or {}).get("bucket") in ("F1", "F2")

    drift_ab = collections.Counter()
    fails = 0
    print("\n=== A：T71 台账 12 条 std 单态化（期望 na:std-mono）===")
    print("     ⚠ 这些地址本身在 527 台账里 ⇒ 第 1 列是「抄台账」的**回归闸**，"
          "第 2 列是**不看台账**的独立判（只靠 L1–L3 证据）")
    for a in CTRL_STD:
        s = int(a, 16)
        r, r2 = judge(s), judge(s, False)
        ok = r["cls"] == CLS_STD
        moved = (not ok) and ledger_moved(s)
        if moved:
            drift_ab["A"] += 1
        fails += 0 if (ok or moved) else 1
        print("  %s %-10s 台账=%-13s 独立=%-13s %s"
              % ("✓" if ok else ("△" if moved else "✗"), a, r["cls"], r2["cls"],
                 "台账已变档（现 F1/F2）" if moved else (r2 if r2["cls"] == CLS_STD else r)["evid"][:74]))
    print("\n=== B：T71 台账 19 条 gdext（16 期望 na:gdext-glue / 3 源码闭包期望 unknown）===")
    for a in CTRL_GDEXT:
        s = int(a, 16)
        r, r2 = judge(s), judge(s, False)
        want = CLS_UNK if a in CTRL_GDEXT_CLOSURE else CLS_GDX
        ok = r["cls"] == want
        moved = (not ok) and ledger_moved(s)
        if moved:
            drift_ab["B"] += 1
        fails += 0 if (ok or moved) else 1
        print("  %s %-10s want=%-13s 台账=%-13s 独立=%-13s %s"
              % ("✓" if ok else ("△" if moved else "✗"), a, want, r["cls"], r2["cls"],
                 "台账已变档（现 F1/F2，T87/T89 之后该函数已被落码）" if moved
                 else (r2 if r2["cls"] == want else r)["evid"][:62]))
    if drift_ab:
        print("  △ 台账已变档 %d 条（A %d / B %d）—— 控制组的**期望**是当年的台账状态，"
              "那些函数后来被落码了 ⇒ 台账模式判 implemented 是对的（与 D 组同一条豁免）；"
              "判据本身仍由「独立」列检验" % (sum(drift_ab.values()), drift_ab["A"], drift_ab["B"]))
    diag = 0
    print("\n=== C：T71 落码的真业务 2 条 + 负对照 3 条（期望非 na）===")
    for a in CTRL_REAL + CTRL_REAL_EXTRA:
        s = int(a, 16)
        r, r2 = judge(s), judge(s, False)
        ok = not r["cls"].startswith("na:")            # 只有**台账模式**算控制组失败
        if not r2["cls"].startswith("na:"):
            diag += 1
        fails += 0 if ok else 1
        print("  %s %-10s 台账=%-13s 独立=%-13s %s"
              % ("✓" if ok else "✗", a, r["cls"], r2["cls"], r["evid"][:58]))
    print("\n=== D：T82 的 F3 裁决 %d 条（回归闸：不许把 F3 判坏）===" % len(F3_LABEL))
    n = agree = drift = split = 0
    for s, want in sorted(F3_LABEL.items()):
        n += 1
        if s not in funcs or s not in cov:
            print("  ✗ %#x 缺少函数或 527 台账行" % s)
            continue
        r = judge(s)
        if r["cls"] == want:
            agree += 1
        elif cov[s]["bucket"] in ("F1", "F2") and r["cls"] == CLS_IMPL:
            drift += 1
        elif (want == CLS_UNK and cov[s]["na_category"] == "na:ghidra-split"
              and (r["cls"], r["sub"]) == (CLS_OTHER, "dup:ghidra-split")):
            split += 1
        else:
            print("  ✗ %-10s T82=%-14s 本工具=%-14s %s"
                  % ("%#x" % s, want, r["cls"], r["evid"][:58]))
    print("  历史 %d 条，一致 %d，已落码 %d，已核为切段 %d，其余 %d"
          % (n, agree, drift, split, n - agree - drift - split))
    fails += int(agree + drift + split != n)
    print("\n  [诊断] C 组独立模式（不看台账）判对 %d/5：结构规则在真业务大函数上会假阳性 2 条"
          "（`0x3b4ec0` / `0x519840`），已登记 docs/06-verification.md (6-132.4/6-132.5)；它们**只影响无 Location 的行**，"
          "独立列仅用于诊断" % diag)
    print("\n控制组结论（预注册 A–D 的**台账模式**）：%s（失败项 %d）"
          % ("全对 ✓" if fails == 0 else "有失败 ✗", fails))
    return 0 if fails == 0 else 1



# ---------------------------------------------------------------------------
# **同源兄弟构建的真名普查**（Android 2.0.60 的 `.symtab` 没被剥离）
#   这是回答"那 12,736 条到底是什么"的**唯一硬证据来源**：同一份源码的另一份构建里，
#   名字还在。Linux 那 13,263 条绝大多数没有 Location ⇒ 用兄弟构建的**构成比例**做代理，
#   并明确标注：这是**推断（代理）**，不是逐条归属。
# ---------------------------------------------------------------------------
ANDROID_SO = os.path.join(REF_DIR, "steam", "android-2.0.60", "libgraphwarrust.so")
CENSUS_TSV = os.path.join(ROOT, "fixtures", "global_triage_android_census.tsv")
MODULES_TSV = os.path.join(ROOT, "fixtures", "global_triage_modules.tsv")
STD_CRATES = {"core", "alloc", "std", "proc_macro", "panic_unwind", "panic_abort", "unwind",
              "compiler_builtins", "hashbrown", "libunwind", "addr2line", "gimli", "object"}
GODOT_CRATES = {"godot_core", "godot_ffi", "godot", "gdext", "godot_macros", "godot_cell"}


def _android_syms():
    import subprocess
    out = subprocess.run(["readelf", "-SW", ANDROID_SO], capture_output=True, text=True).stdout
    secs = {}
    for ln in out.splitlines():
        m = re.match(r"\s*\[\s*\d+\]\s+(\S+)\s+(\S+)\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)", ln)
        if m:
            secs[m.group(1)] = (int(m.group(3), 16), int(m.group(5), 16))
    lo, sz = secs[".text"]
    out = subprocess.run(["readelf", "-sW", ANDROID_SO], capture_output=True, text=True).stdout
    by = collections.defaultdict(list)
    for ln in out.splitlines():
        p = ln.split()
        if len(p) < 8 or p[3] != "FUNC" or p[6] == "UND":
            continue
        try:
            val = int(p[1], 16)
        except ValueError:
            continue
        if not (lo <= val < lo + sz):
            continue
        name = ln.split(None, 7)[7].strip() if len(ln.split(None, 7)) > 7 else p[7]
        by[val].append(name)
    return by


def _crate_tokens(name, reg3):
    out = set()
    for k in STD_CRATES | GODOT_CRATES | reg3 | {"graphwarrust"}:
        if ("%d%s" % (len(k), k)) in name or (k + "..") in name or (k + "::") in name:
            out.add(k)
    for m in re.finditer(r"Cs[0-9A-Za-z]{16}_(\d+)([A-Za-z0-9_]+)", name):
        L = int(m.group(1))
        t = m.group(2)
        if len(t) == L:
            out.add(t)
    return out


def cmd_android_census(argv):
    """写 `fixtures/global_triage_android_census.tsv` + `fixtures/global_triage_modules.tsv`。"""
    if not os.path.exists(ANDROID_SO):
        raise SystemExit("缺 Android 2.0.60 构建：%s" % ANDROID_SO)
    reg3 = set()
    for x in ("aho-corasick", "anstream", "anstyle", "base64", "bytes", "chrono",
              "clap_builder", "clap_lex", "flate2", "hound", "http", "httparse", "hyper",
              "hyper-util", "idna", "ipnet", "log", "memchr", "miniz_oxide", "neli",
              "once_cell", "openh264", "percent-encoding", "rand", "regex", "regex-automata",
              "regex-syntax", "reqwest", "ring", "rustls", "serde", "serde_json", "socket2",
              "spin", "strsim", "tiny_http", "tinyvec", "tokio", "tower", "tracing-core",
              "unicode-bidi", "unicode-normalization", "untrusted", "url", "want", "webpki",
              "hyper-rustls", "http-body-util", "futures-channel", "futures-core",
              "futures-util", "chunked_transfer", "socket2", "httparse", "httpdate"):
        reg3.add(x.replace("-", "_"))
    by = _android_syms()

    def classify(names):
        toks = set()
        for n in names:
            toks |= _crate_tokens(n, reg3)
        n0 = names[0]
        is_game = any("graphwarrust" in n for n in names)
        glue = any(("drop_in_place" in n or "drop$LT" in n) for n in names)
        if is_game:
            if any(t in STD_CRATES for t in toks) and "12graphwarrust" not in n0:
                return "game:std-glue" if glue else "game:generic"
            return "game"
        if any(t in GODOT_CRATES for t in toks):
            return "gdext"
        for k in ("core", "alloc", "std", "panic_unwind", "panic_abort", "unwind",
                  "compiler_builtins", "hashbrown", "libunwind"):
            if k in toks:
                return k
        if toks:
            t = sorted(toks)[0]
            return ("gdext" if t in GODOT_CRATES else "3rd:" + t)
        if re.match(r"^(_ZN7Wels|Wels|_GLOBAL__N_1)", n0) or n0.startswith("__cxa"):
            return "cpp:openh264"
        return "other"

    cen = collections.Counter()
    mods = collections.Counter()
    shape = collections.Counter()
    for a, names in by.items():
        f = classify(names)
        cen[f] += 1
        if f.startswith("game"):
            n0 = names[0]
            m = re.search(r"12graphwarrust(\d+)([A-Za-z0-9_]+)", n0)
            mod = m.group(2)[:int(m.group(1))] if m else None
            if mod is None:
                m2 = re.search(r"graphwarrust\.\.([a-z0-9_]+)", n0)
                mod = m2.group(1) if m2 else "<none>"
            mods[mod] += 1
            if any("drop_in_place" in n or "drop$LT" in n for n in names):
                shape["drop-glue"] += 1
            elif "closure" in n0:
                shape["closure"] += 1
            else:
                shape["fn"] += 1
    tot = len(by)
    agg = collections.Counter()
    for k, v in cen.items():
        agg[k.split(":")[0]] += v
    with open(CENSUS_TSV, "w", encoding="utf-8") as fh:
        fh.write("# global_triage_android_census.tsv —— Android 2.0.60 `.symtab` 真名普查（tools/global_triage.py --android-census）\n")
        fh.write("# 用途：Linux 13,263 条里绝大多数没有 Location ⇒ 用**同源兄弟构建**的真名构成做代理（**推断，不是逐条归属**）\n")
        fh.write("# 口径：`.text` 内 FUNC 符号按地址去重；名字 = .symtab 原始 mangled 名；族 = 名字里的 crate token\n")
        fh.write("# Android=12609 个 .text 函数；Linux=13263（同一套源码的另一份构建，平台层差异 ~654 条）\n")
        fh.write("scope\tkey\tcount\n")
        for k, v in agg.most_common():
            fh.write("family\t%s\t%d\n" % (k, v))
        for k, v in sorted(cen.items(), key=lambda kv: -kv[1]):
            fh.write("detail\t%s\t%d\n" % (k, v))
        for k, v in sorted(shape.items()):
            fh.write("game_shape\t%s\t%d\n" % (k, v))
        for k, v in sorted(mods.items(), key=lambda kv: -kv[1]):
            fh.write("game_module\t%s\t%d\n" % (k, v))
        fh.write("total\tall\t%d\n" % tot)
    print("写出 %s（%d 条函数；game %d）" % (CENSUS_TSV, tot,
                                        sum(v for k, v in cen.items() if k.startswith("game"))))
    # ---- 模块表：Android 真名计数 + Linux 527 台账 ----
    noloc = None if getattr(argv, "no_noloc", False) else load_noloc_counts()
    if getattr(argv, "no_noloc", False):
        print("（--no-noloc：不写 lin_fns_noloc 列，输出与 T105 之前逐字节相同）")
    elif noloc is None:
        print("⚠ 缺 fixtures/denom_outside.tsv ⇒ 不出 lin_fns_noloc 列"
              "（先跑 $PY tools/global_triage.py --denom-outside）")
    bnd = read_boundary()
    cov = {int(r["addr"], 16): r for r in read_cov()}
    lin = collections.Counter()
    lin_f12 = collections.Counter()
    for a, r in cov.items():
        mod = os.path.basename(bnd.get(a, {}).get("loc_main_file") or "")
        if mod:
            lin[mod] += 1
            if r["bucket"] in ("F1", "F2"):
                lin_f12[mod] += 1
    f3 = collections.Counter()
    f3real = collections.Counter()
    for a, row in cov.items():
        if row["bucket"] != "F3":
            continue
        mod = os.path.basename(bnd[a]["loc_main_file"])
        f3[mod] += 1
        if ledger_label(row)[0] == CLS_REAL:
            f3real[mod] += 1
    allmods = sorted(set(k + ".rs" if not k.endswith(".rs") else k for k in mods)
                     | set(lin) | set(f3))
    with open(MODULES_TSV, "w", encoding="utf-8") as fh:
        fh.write("# global_triage_modules.tsv —— 按模块的全局缺口表（tools/global_triage.py --android-census）\n")
        fh.write("# android_fns = 同源 Android 构建里该模块的**真名**函数数（观测，但属**兄弟构建**）\n")
        fh.write("# lin527 = Linux 侧能按 panic::Location 硬归属到该模块的函数数；lin_F1F2 = 其中已实现\n")
        fh.write("# lin_F3 = function_coverage.tsv 中所有 F3，含 T82 之后登记的地址。"
                 "lin_F3_real = 其中 na_ledger_full.tsv 判 real-missing 的条数。\n")
        fh.write("# gap_proxy = android_fns − lin_F1F2（**代理估计**：Android 比 Linux 少 654 条函数，平台层差异未扣）\n")
        if noloc is not None:
            fh.write("# lin_fns_noloc = 沿用 T105 列名。该模块在 Android 无项目行号的源码组数，不能据此判断 Linux 行号\n")
            fh.write("#   （= `fixtures/denom_outside.tsv` 里 verdict 以 `/denom:no-loc` 结尾、且 form=business 的**源码组**数；\n")
            fh.write("#    按模块、类型、方法归组，闭包归父方法。判据与修订见 fixtures/denom_outside_plan.txt）\n")
            fh.write("#   gap_proxy 按机器码地址计算，此列按源码组计数，两者不可相加。\n")
        hdr_cols = "module\tandroid_fns\tlin527\tlin_F1F2\tlin_F3\tlin_F3_real\tgap_proxy"
        if noloc is not None:
            hdr_cols += "\tlin_fns_noloc"
        fh.write(hdr_cols + "\n")
        rows = []
        for m in allmods:
            key = m[:-3] if m.endswith(".rs") else m
            row = [m, mods.get(key, 0), lin.get(m, 0), lin_f12.get(m, 0),
                   f3.get(m, 0), f3real.get(m, 0), mods.get(key, 0) - lin_f12.get(m, 0)]
            if noloc is not None:
                row.append((noloc or {}).get(m, 0))
            rows.append(tuple(row))
        rows.sort(key=lambda r: (-r[1], -r[2]))
        for r in rows:
            fh.write("\t".join(str(x) for x in r) + "\n")
    print("写出 %s（%d 个模块）" % (MODULES_TSV, len(rows)))
    return 0


# ---------------------------------------------------------------------------
# T105：**527 分母之外**的真实源码函数（"分母外缺口"）全量量化
#   预注册：fixtures/denom_outside_plan.txt（commit 342b534，**先提交后跑**）
#   产出：fixtures/denom_outside.tsv（一行 = Android 游戏本 crate 的一条机器码）
#   用途：`--android-census` 给 `fixtures/global_triage_modules.tsv` 加 `lin_fns_noloc` 列；
#         `tools/function_coverage.py` 读同一份 TSV 给 527 台账加同名列并打第四口径 D。
#
#   为什么：527 分母用 `panic::Location` 建 ⇒ **体内没有 Location 的原版函数永远进不了分母、
#   也永远不出现在"缺口"里**。t97（root_node 3 条）/ t102（graphwar_plane 3 条）/
#   t101（graphwar_nodes 18 条 = 2 个源码函数）三个 agent 各自撞上同一堵墙。
# ---------------------------------------------------------------------------
DENOM_TSV = os.path.join(ROOT, "fixtures", "denom_outside.tsv")
DENOM_BINARY = os.path.join(REF_DIR, "steam", "2026-08-28", "libgraphwarrust.so")
DENOM_VOL_CAP = 0x800                 # T82/T85 M4，**逐字继承**，一条阈值都没改
_DENOM_HASH = re.compile(r"::h[0-9a-f]{16}$")
_DENOM_CLOSURE = "{{closure}}"
# 形态 → (类别, 子类)。形态判据见预注册 §2.2
DENOM_FORM_CLASS = {
    "drop-glue": ("na:other", "drop-glue"),
    "reg-table": ("na:gdext-glue", "reg-table"),
    "call-shim": ("na:gdext-glue", "call-shim"),
    "ctor-shell": ("na:gdext-glue", "ctor-shell"),
    "virtual-shim": ("na:gdext-glue", "virtual-shim"),
    "class-id": ("na:gdext-glue", "class-id"),
    "clap-derive": ("na:other", "clap-derive"),
    "macro-derive": ("na:other", "macro-derive"),
    "closure": ("na:other", "closure-in-fn"),
}


def _denom_game_key(path):
    # Both 2.0.60 builds store the project's flat paths relative to the crate.
    # In particular, absolute Godot build/.../out/*.rs paths are not game code.
    return re.fullmatch(r"src/[A-Za-z_][A-Za-z_0-9]*\.rs", path) is not None


def _denom_android():
    """G = Android `.text` 内任一 `.symtab` 名含 `graphwarrust` 的地址（去重）。

    枚举口径与 `_android_syms()` 同源（同一份 `.symtab`），但这里**保留 size** 并算
    `real_span = min(st_size, 下一个 FUNC 地址 − 本地址)`（T101 §149：`st_size` 会被重叠符号骗）。
    """
    import naming_android as NA
    side = NA.Side(ANDROID_SO, "android")
    t = side.text
    lo, hi = t["addr"], t["addr"] + t["size"]
    syms = [s for s in side.elf.symtab()
            if s["type"] == NA.STT_FUNC and s["size"] > 0 and lo <= s["value"] < hi]
    by, size = collections.defaultdict(list), {}
    for s in syms:
        by[s["value"]].append(s["name"])
        size[s["value"]] = max(size.get(s["value"], 0), s["size"])
    addrs = sorted(a for a, ns in by.items() if any("graphwarrust" in n for n in ns))
    starts = sorted(by)
    nxt = {v: (starts[i + 1] if i + 1 < len(starts) else hi) for i, v in enumerate(starts)}
    return side, by, size, nxt, addrs


def _denom_demangle(by, addrs):
    import naming_android as NA
    flat, owner = [], []
    for va in addrs:
        for n in by[va]:
            flat.append(n)
            owner.append(va)
    dem = NA.demangle_all(flat)
    out = collections.defaultdict(list)
    for va, d in zip(owner, dem):
        out[va].append(d)
    return out


def _denom_pick(dems):
    """预注册 §2.0：能解出游戏模块的第一个名字；否则 `.symtab` 顺序第一个。"""
    import naming_android as NA
    for d in dems:
        p = NA.parse_name(d)
        if p is not None:
            return d, p
    return dems[0], NA.parse_name(dems[0])


def _denom_ident(d, parsed):
    """源码身份 (module, owner, method)：抹泛型实参、抹 h<hash>、`{{closure}}` 归父。"""
    d = _DENOM_HASH.sub("", d)
    if _DENOM_CLOSURE in d:
        d = d.split(_DENOM_CLOSURE)[0]
    method = None
    if ">::" in d:
        method = d[d.rindex(">::") + 3:]
    elif "::" in d:
        method = d.split("::")[-1]
    if method:
        method = re.sub(r"<.*", "", method).strip(":<> ")
    if not method and parsed:
        method = re.sub(r"<.*", "", parsed[2] or "").strip()
    module = (parsed[0] if parsed else None) or "<none>"
    owner = (parsed[1] if parsed else None) or "_"
    return (module, owner, method or "_")


def _denom_form(d, mangled):
    """预注册 §2.2 形态判定（顺序 = §2.5 优先级）。"""
    if "drop_in_place" in mangled or "drop_in_place" in d:
        return "drop-glue"
    if "ptrcall_fn" in mangled or "varcall_fn" in mangled:
        return "call-shim"          # 先于 reg-table：T97 对 `__register_exports::ptrcall_fn` 判 call-shim
    for k in ("__register_methods", "__register_constants", "__register_exports"):
        if k in mangled:
            return "reg-table"      # __register_exports：§9 勘误 E1（T97 已发表先例 0x43f634）
    if ("virtual_fn" in mangled or "virtual_call" in mangled
            or "__default_virtual_call" in mangled):
        return "virtual-shim"
    if "class_id" in mangled:
        return "class-id"
    if "__inner_init" in mangled or "__init" in mangled:
        return "ctor-shell"
    if "clap_builder::derive" in d or "clap::derive" in d:
        return "clap-derive"
    if re.search(r" as serde::de::(Visitor|Expected)>", d) \
            or re.search(r" as core::clone::Clone>::clone", d):
        return "macro-derive"
    if _DENOM_CLOSURE in d:
        return "closure"
    return "business"


def _denom_android_feats(side, ranges):
    import naming_android as NA
    feats = NA.extract(side, ranges, arm64=True)
    out = {}
    for va, f in feats.items():
        game = sorted({"%s:%d" % (os.path.basename(p), ln)
                       for p, ln in f["locs"] if _denom_game_key(p)})
        other = sorted({"%s:%d" % (os.path.basename(p), ln)
                        for p, ln in f["locs"] if not _denom_game_key(p)})
        out[va] = dict(size=f["size"], game=game, other=other, calls=tuple(f["calls"]))
    return out


def _denom_arm64_callsites(side):
    """全 `.text` 一遍：{target: [bl 调用点…]}。"""
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    t = side.text
    code = side.elf.data[t["offset"]:t["offset"] + t["size"]]
    out = collections.defaultdict(list)
    for ins in md.disasm(code, t["addr"]):
        if ins.mnemonic == "bl" and ins.operands and ins.operands[0].type == 2:
            out[ins.operands[0].imm].append(ins.address)
    return out


def _denom_relative_addends(elf):
    import naming_android as NA
    c = collections.Counter()
    for _roff, typ, _sym, radd in NA.rela_entries(elf, ".rela.dyn"):
        if typ == 1027:                    # R_AARCH64_RELATIVE
            c[radd] += 1
    return c


def _denom_linux_keys():
    """L527 的 Location 键集：**只用已入库的 `fixtures/boundary_audit.tsv`**（不重扫 Linux）。"""
    out = {}
    for ln in open(os.path.join(ROOT, "fixtures", "boundary_audit.tsv"), encoding="utf-8"):
        if ln.startswith("#"):
            continue
        p = ln.rstrip("\n").split("\t")
        if p[0] == "addr" or not p[0].startswith("0x"):
            continue
        lines = set(int(x) for x in p[4].split(",") if x.strip().isdigit())
        others = {}
        for chunk in p[6].split(";"):
            m = re.match(r"src/(\S+?)\((\d+)\)", chunk.strip())
            if m:
                others[m.group(1)] = int(m.group(2))
        out[int(p[0], 16)] = dict(name=p[1], main=os.path.basename(p[3]), lines=lines,
                                  others=others)
    return out


def _denom_linux_selftest(lin):
    """预注册 §5 C5：用同一套 Location 解析对 527 行复算 `(主文件, 主文件行数)` 与台账对照。"""
    import naming_android as NA
    import pickle
    linux_side = NA.Side(DENOM_BINARY, "linux")
    with open(NA.find(NA.GHIDRA_REL), "rb") as stream:
        g = pickle.load(stream)
    gs = sorted(int(x, 16) if isinstance(x, str) else int(x) for x in g)
    fdes = dict(NA.fde_ranges(linux_side.elf))
    starts = sorted(set(gs) | set(fdes))
    pos = {v: i for i, v in enumerate(starts)}
    ranges = {}
    for va in lin:
        if va in fdes:
            ranges[va] = fdes[va]
        else:
            i = pos.get(va)
            nxt = starts[i + 1] if (i is not None and i + 1 < len(starts)) else va + 0x40
            ranges[va] = max(0x10, nxt - va)
    feats = NA.extract(linux_side, ranges, arm64=False)
    same, diff, noloc, detail = 0, 0, 0, []
    for va, rec in sorted(lin.items()):
        per = collections.Counter()
        for path, _line in feats[va]["locs"]:
            if _denom_game_key(path):
                per[os.path.basename(path)] += 1
        if not per:
            noloc += 1
            detail.append((va, "复算无 game 键", "%s×%d" % (rec["main"], len(rec["lines"]))))
            continue
        main = min(per, key=lambda m: (-per[m], m))     # = boundary_audit.pick_main 同规则
        if main == rec["main"] and per[main] == len(rec["lines"]):
            same += 1
        else:
            diff += 1
            detail.append((va, "%s×%d" % (main, per[main]),
                           "%s×%d" % (rec["main"], len(rec["lines"]))))
    return dict(total=len(lin), same=same, diff=diff, noloc=noloc, detail=detail)


def _denom_ours_index():
    """{module: [(path, lineno, text)]}；module→我方文件 用 `docs/coverage-matrix.tsv` 的 ours 列。"""
    matrix = os.path.join(ROOT, "docs", "coverage-matrix.tsv")
    files = {}
    for ln in open(matrix, encoding="utf-8"):
        if ln.startswith("#"):
            continue
        p = ln.rstrip("\n").split("\t")
        if len(p) < 6 or not p[0].endswith(".rs"):
            continue
        mod = p[0][:-3]
        ours = p[5].strip()
        files[mod] = [x for x in re.split(r"[+,]", ours) if x.strip().endswith(".rs")]
    out, extra = {}, {}
    for fn in sorted(os.listdir(os.path.join(REPO_ROOT, "src"))):
        if not fn.endswith(".rs"):
            continue
        path = os.path.join(REPO_ROOT, "src", fn)
        try:
            rows = [(path, i, t) for i, t in
                    enumerate(open(path, encoding="utf-8", errors="replace"), 1)]
        except OSError:
            continue
        extra[fn[:-3]] = rows
    for mod in set(list(files) + list(extra)):
        want = [os.path.basename(x) for x in files.get(mod, [])] or [mod + ".rs"]
        bag = []
        for fn in want:
            key = fn[:-3] if fn.endswith(".rs") else fn
            bag.extend(extra.get(key, []))
        if not bag:                        # 映射文件不在 src（如被拆/改名）⇒ 回退到同名文件
            bag = extra.get(mod, [])
        out[mod] = bag
    return out, extra


def _denom_find_fn(rows, method):
    if not method or method == "_":
        return None
    pat = re.compile(r"\bfn\s+" + re.escape(method) + r"\s*(?:<|\()")
    for path, i, t in rows or []:
        s = t.lstrip()
        if s.startswith("//") or s.startswith("#["):
            continue
        if pat.search(t):
            return "%s:%d" % (os.path.relpath(path, REPO_ROOT), i)
    return None


def _denom_fn_index(rows):
    """`{fn 名: "path:line"}`（**首次出现**那行）—— `_denom_find_fn` 的**索引版**，语义逐字等价。

    T137 的**纯性能**改动（判据/阈值/返回顺序一字未改）：原实现 `_denom_ours_lookup` 对**每个源码组**
    都把全 `src/` 重扫一遍（742 组 × ~30 万行），实测占 `--denom-outside` 总时长 8.26/14.7 s（56%）。
    等价性论证：`_denom_find_fn` 对每个名字找的是「按行序第一次出现、跳过整行 `//` 与 `#[` 行、
    `\\bfn\\s+<名>\\s*(?:<|\\()` 命中」的位置；本索引用同一正则的 `finditer` 建同样的「首次出现」映射，
    同一行内多个 `fn` 时取最先出现的那个（与逐名字重扫一致）。
    证据：本改动前后重跑 `--denom-outside`，`fixtures/denom_outside.tsv` **md5 逐字节相同**（见 docs/06-verification.md (6-180.5)）。
    """
    idx = {}
    pat = re.compile(r"\bfn\s+([A-Za-z0-9_]+)\s*(?:<|\()")
    for path, i, t in rows or []:
        if "fn" not in t:                      # 快速预筛：绝大多数行没有 `fn`，不必跑正则
            continue
        s = t.lstrip()
        if s.startswith("//") or s.startswith("#["):
            continue
        for m in pat.finditer(t):
            idx.setdefault(m.group(1), "%s:%d" % (os.path.relpath(path, REPO_ROOT), i))
    return idx


def _denom_typed_lookup(module, owner, method, own_idx, all_idx):
    """经审计的类型边界：同名 new/load 必须词法上属于原 owner。

    玩家档案旧伪入口移除后，裸名查找曾误命中 AxisDrawer::new 和
    GraphwarReplayPlayer::load。只收紧本次已审计边界，不据此宣称其余行已验真。
    """
    pat = re.compile(r"\bfn\s+" + re.escape(method) + r"\s*(?:<|\()")
    candidates = [("own-module", own_idx.get(module, []))]
    candidates += [("elsewhere", rows) for mod, rows in all_idx.items() if mod != module]
    for how, rows in candidates:
        for path, line, text in rows:
            if text.lstrip().startswith(("//", "#[")) or not pat.search(text):
                continue
            relative = os.path.relpath(path, REPO_ROOT)
            ty, _, proven = _denom_enclosing_impl(relative, line)
            if not proven:
                continue
            if ty == owner:
                return how, "%s:%d" % (relative, line)
    return "missing", ""


def _denom_ours_lookup(module, method, own_idx, all_idx, own_fn=None, all_fn=None):
    """三级：①本模块映射文件里（强）②别的 src 文件里同名 fn（弱，跨模块同名）③_scaffold。

    `own_fn`/`all_fn` = 预先建好的 `{mod: {fn 名: "path:line"}}`（T137 索引版，见 `_denom_fn_index`）。
    不传这两个参数时走**原来的逐行重扫**（兼容旧调用方；两条路径结果相同）。
    """
    if not method or method == "_":
        return "missing", ""
    # 构造器还有同名控制器和 PCM 状态方法，核对实机播放器记录。
    if module == "graphwar_audio_control" and method == "new":
        return _denom_typed_lookup(module, "EffectAudioData", method, own_idx, all_idx)
    if module == "graphwar_player_config" and method in ("new", "load"):
        return _denom_typed_lookup(module, "GraphwarPlayerConfig", method, own_idx, all_idx)
    # 同名函数还出现在 PlaneIntent、GraphwarPlaneCore 和 EntityDrawerHost。
    # 它们没有原版的节点借用与写入边界。按原版名选择节点 impl。
    if module == "graphwar_plane" and method in ("clear_state", "update_entities"):
        return _denom_typed_lookup(module, "GraphwarPlane", method, own_idx, all_idx)
    # FunctionDrawerCore 也有同名的模拟方法。原版入口操作的是实机的 Line2D 和画布。
    if module == "function_drawer" and method in (
            "remove_function", "update_transform", "update_function_fade", "draw"):
        return _denom_typed_lookup(module, "FunctionDrawer", method, own_idx, all_idx)
    if module == "entity_drawer" and method in ("update_name_label", "draw_offset_triangle"):
        return _denom_typed_lookup(module, "EntityDrawer", method, own_idx, all_idx)
    if own_fn is not None and all_fn is not None:
        hit = own_fn.get(module, {}).get(method)
        if hit:
            return "own-module", hit
        for mod, fxs in all_fn.items():
            if mod == module:
                continue
            hit = fxs.get(method)
            if hit:
                return "elsewhere", hit
    else:
        hit = _denom_find_fn(own_idx.get(module), method)
        if hit:
            return "own-module", hit
        for mod, rows in all_idx.items():
            if mod == module:
                continue
            hit = _denom_find_fn(rows, method)
            if hit:
                return "elsewhere", hit
    d = os.path.join(ROOT, "scaffold")
    if os.path.isdir(d):
        pat = re.compile(r"\bfn\s+" + re.escape(method) + r"\s*(?:<|\()")
        for fn in sorted(os.listdir(d)):
            if not fn.endswith(".rs"):
                continue
            try:
                txt = open(os.path.join(d, fn), encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            if pat.search(txt):
                return "scaffold-only", "re/scaffold/" + fn
    return "missing", ""


def _denom_classify(side, by, size, nxt, addrs, dems, feats, bl, rel, lin, own_idx, all_idx):
    rows = []
    for va in addrs:
        d, parsed = _denom_pick(dems[va])
        ident = _denom_ident(d, parsed)
        form = _denom_form(d, by[va][0])
        f = feats[va]
        ks = set()
        for k in f["game"]:
            fn, _, line = k.rpartition(":")
            ks.add((fn, int(line)))
        k_join = sorted(lv for lv, lr in lin.items()
                        if ks & {(lr["main"], x) for x in lr["lines"]})
        n_join = sorted(lv for lv, lr in lin.items()
                        if _denom_norm(lr["name"]) == _denom_norm(d))
        rows.append(dict(addr=va, d=d, ident=ident, form=form, st_size=size[va],
                         real_span=min(size[va], max(1, nxt[va] - va)),
                         n_sym=len(by[va]), game=f["game"], other=f["other"],
                         rel32=len(bl.get(va, ())), slot=rel.get(va, 0),
                         k_join=k_join, n_join=n_join))
    return rows


def _denom_norm(d):
    d = _DENOM_HASH.sub("", d).split(_DENOM_CLOSURE)[0]
    d = re.sub(r"<.*", "", d).replace("graphwarrust::", "")
    if d.endswith(".rs"):
        d = d[:-3]
    return "::".join(x for x in d.split("::") if x)


def _denom_event_lookup(r, own_idx, all_idx, own_fn, all_fn):
    """A serde impl and the inherent GraphwarEvent method share a bare name.

    Only exclude a proven inherent hit for the trait. The original D1/D2
    checks still decide whether a missing method belongs to the derive.
    """
    module, owner, method = r["ident"]
    if owner == "GraphwarEvent":
        return _denom_typed_lookup(module, owner, method, own_idx, all_idx)
    how, hit = _denom_ours_lookup(module, method, own_idx, all_idx, own_fn, all_fn)
    trait = _DENOM_SERDE_IMPL.search(r["d"])
    if (how == "own-module" and owner == "_" and trait
            and trait.group(2).split("::")[-1] == "GraphwarEvent"):
        # A real trait impl may follow the inherent one. The fast index
        # retains only the first hit, so check every same-name candidate
        # before allowing the derive evidence to count.
        pat = re.compile(r"\bfn\s+" + re.escape(method) + r"\s*(?:<|\()")
        for filename, line, text in own_idx[module]:
            if text.lstrip().startswith(("//", "#[")) or not pat.search(text):
                continue
            path = os.path.relpath(filename, REPO_ROOT)
            ty, head, proven = _denom_enclosing_impl(path, line)
            if not (proven and ty == "GraphwarEvent" and re.fullmatch(
                    r"\s*impl\s+GraphwarEvent\s*\{\s*", _denom_read_src(path)[head - 1])):
                return how, "%s:%d" % (path, line)
        return "missing", ""
    return how, hit


def _denom_verdicts(rows, own_idx, all_idx):
    grp_loc, grp_ours = {}, {}
    # T137：fn 索引只建一次（纯性能；语义与 `_denom_find_fn` 逐字等价，见 `_denom_fn_index` 的注释）。
    #   原来每个源码组重扫全 src ⇒ 742 组 × ~30 万行 = 8.26 s（占总时长 56%）。
    own_fn = {m: _denom_fn_index(v) for m, v in own_idx.items()}
    all_fn = {m: _denom_fn_index(v) for m, v in all_idx.items()}
    for r in rows:
        k = r["ident"]
        grp_loc[k] = grp_loc.get(k, False) or bool(r["game"])
        if k not in grp_ours:
            if k[0] == "graphwar_event":
                grp_ours[k] = _denom_event_lookup(r, own_idx, all_idx, own_fn, all_fn)
            else:
                grp_ours[k] = _denom_ours_lookup(k[0], k[2], own_idx, all_idx, own_fn, all_fn)
    for r in rows:
        form = r["form"]
        if form != "business":
            cat, sub = DENOM_FORM_CLASS[form]
            if r["st_size"] > DENOM_VOL_CAP:
                r["verdict"], r["subclass"] = "unknown", "volume-gate"
                r["note"] = ("宏形态但 st_size 0x%x > VOL_CAP 0x%x ⇒ 逐字继承 T82 §2.5 降 unknown"
                             "（T97 有同款先例 unknown/volcap:past-cap）" % (r["st_size"], DENOM_VOL_CAP))
            else:
                r["verdict"], r["subclass"] = cat, sub
                r["note"] = "名字形态=%s；st_size 0x%x ≤ VOL_CAP" % (form, r["st_size"])
            continue
        if grp_loc[r["ident"]]:
            r["verdict"], r["subclass"] = "denom:in", "has-game-loc"
            r["note"] = "组内至少一条地址体内有游戏 Location 键（观测）⇒ 源码函数有 panic 点 ⇒ 不属分母外"
        else:
            how, where = grp_ours[r["ident"]]
            r["verdict"] = {"own-module": "implemented", "elsewhere": "implemented-alt",
                            "scaffold-only": "scaffold-only"}.get(how, "real-missing")
            r["verdict"] += "/denom:no-loc"
            r["subclass"] = "denom:no-loc"
            r["ours_hint"], r["ours_how"] = where, how
            r["note"] = ("组内全部地址 gameLOC=0（**观测**）⇒ 结构上进不了 527 分母"
                         "（Linux 侧亦无 = **推断**，缺跨构建键）")
            if r["ident"][0] == "graphwar_player_config" and r["ident"][2] in ("new", "load"):
                r["note"] += "；类型边界已审计：排除其他类型裸名碰撞，只接受 GraphwarPlayerConfig 的 impl 方法（docs/16 §26.4）"
        if r["st_size"] > DENOM_VOL_CAP:
            r["note"] += "；st_size 0x%x > VOL_CAP（business 不受体积闸约束，只登记）" % r["st_size"]
    return rows, grp_loc, grp_ours


def _denom_owner_key(r):
    """原符号区分 T::f、<T as Trait>::f 与模块自由函数。无法解析时不猜。"""
    module, owner, method = r["ident"]
    sym = _DENOM_HASH.sub("", r["d"])
    prefix = "graphwarrust::" + module + "::"
    if owner == "_":
        return ("", "", method) if sym == prefix + method else None
    if sym == prefix + owner + "::" + method:
        return owner, "", method
    m = re.fullmatch(r"<" + re.escape(prefix + owner) + r" as ([\w:]+)>::"
                     + re.escape(method), sym)
    if m:
        return owner, m[1].split("::")[-1], method
    return None


def _denom_resolve_owners(rows, own_idx):
    """T105 判词和 MANUAL 对照保持独立。只为 X 组选择唯一、同模块的词法落点。"""
    import function_coverage as fc

    groups = collections.defaultdict(list)
    for r in rows:
        if r["verdict"].endswith("/denom:no-loc"):
            groups[r["ident"]].append(r)

    files = {}
    candidates = collections.defaultdict(list)
    for module in sorted({k[0] for k in groups}):
        for path in sorted({p for p, _, _ in own_idx.get(module, [])}):
            rel_p = os.path.relpath(path, REPO_ROOT)
            if rel_p not in files:
                files[rel_p] = fc.scan_file(rel_p)[0]
            for fn in files[rel_p]:
                if fn.has_body and not fn.is_test and not fn.is_local:
                    key = (fn.impl_type, fn.impl_trait, fn.name)
                    candidates[module, key].append("%s:%d" % (rel_p, fn.line))

    counts = collections.Counter()
    for ident, members in groups.items():
        module, owner, method = ident
        keys = {_denom_owner_key(r) for r in members}
        key = next(iter(keys)) if len(keys) == 1 else None
        hits = candidates.get((module, key), [])
        tags = {r["subclass"] for r in members}
        if tags == {"no-loc:layered"}:
            # 保留旧表中仅有注释锚点的类别。当前 Backtracer 已改用固有方法。
            counts["layered"] += 1
            continue
        if "no-loc:typed-anchor" in tags:
            if tags != {"no-loc:typed-anchor"} or any(hits != [r["ours_hint"]] for r in members):
                raise SystemExit("MANUAL 锚点与类型复核不符：%s" % (ident,))
            counts["typed-anchor"] += 1
            continue
        if len(hits) == 1:
            kind = "free" if owner == "_" else "trait" if key[1] else "inherent"
            detail = ("trait " + key[1]) if key[1] else ("自由函数" if not key[0] else "固有方法")
        else:
            kind = "review"
            detail = ("组内符号不一致或未解析" if key is None else
                      "同模块无类型与方法均匹配的函数" if not hits else "同模块有多个匹配函数")
        counts[kind] += 1
        for r in members:
            r["subclass"] = "no-loc:" + kind
            r["ours_hint"] = hits[0] if len(hits) == 1 else ""
            r["note"] += "；" + detail
    return counts


def _denom_control(rows, by_verdict, verbose=True):
    """预注册 §5 的 C0–C5。返回 (ok, 明细行)。"""
    out = []
    ok = True

    def gap_rows(path, iver=10, isub=11):
        rows_ = {}
        for ln in open(os.path.join(ROOT, path), encoding="utf-8"):
            if ln.startswith("#"):
                continue
            p = ln.rstrip("\n").split("\t")
            if len(p) > isub and p[0].startswith("0x"):
                rows_[int(p[0], 16)] = dict(size=p[1], name=p[2], ver=p[iver], sub=p[isub])
        return rows_

    def get(va):
        return by_verdict.get(va)

    # C0：口径自校验
    c0_g = len(rows)
    c0_l = len(_denom_linux_keys())
    out.append(("C0", "|G| = %d（期望 1244）、|L527| = %d（期望 527）" % (c0_g, c0_l),
                c0_g == 1244 and c0_l == 527))
    ok &= out[-1][2]
    # C1/C2/C3：t101 18 / t102 3 / t97 3
    for tag, path, kw, n_exp in (("C1", "fixtures/gap_nodes.tsv", {}, 18),
                                 ("C2", "fixtures/gap_plane.tsv", dict(iver=3, isub=4), 3),
                                 ("C3", "fixtures/gap_rootnode.tsv", {}, 3)):
        g = gap_rows(path, **kw)
        want = [va for va, r in g.items() if r["ver"].startswith("real-missing")]
        bad = []
        for va in want:
            r = get(va)
            if r is None or not r["verdict"].endswith("denom:no-loc") or r["game"]:
                bad.append((va, r["verdict"] if r else "缺失",
                            len(r["game"]) if r else -1))
        out.append((tag, "%s：%d/%d 条判进 denom:no-loc 且 gameLOC=0" % (path, len(want) - len(bad), len(want)),
                    not bad and len(want) == n_exp))
        if bad:
            out.append((tag, "   偏差 %s" % bad, False))
        ok &= out[-1][2]
    # C4a：负对照（有 Location 的必须 denom:in）
    r = get(0x39A6F0)
    good = bool(r) and r["verdict"] == "denom:in" and len(r["game"]) > 0
    out.append(("C4a", "android 0x39a6f0（root_node::ready，K=%s）判 %s"
                % (len(r["game"]) if r else "?", r["verdict"] if r else "缺失"), good))
    ok &= good
    # C4b：t97 的 27 条 na:* 一条都不许变 business
    g = gap_rows("fixtures/gap_rootnode.tsv")
    na_rows = [(va, r) for va, r in g.items() if r["ver"].startswith("na:")]
    bad = [(va, get(va)["verdict"] if get(va) else "缺失") for va, _r in na_rows
           if not (get(va) and get(va)["verdict"].startswith("na:"))]
    out.append(("C4b", "t97 27 条 na:* 里仍判 na:* 的 %d / %d" % (len(na_rows) - len(bad), len(na_rows)),
                not bad and len(na_rows) == 27))
    if bad:
        out.append(("C4b", "   偏差 %s" % bad[:6], False))
    ok &= out[-1][2]
    # C4c：T98 三条手写方法的边界（serialize/deserialize 不许被 macro-derive 吞掉）
    t98 = [r for r in rows
           if r["ident"][0] == "graphwar_event"
           and r["ident"][2] in ("serialize", "deserialize",
                                 "make_new_connection_request_event")]
    bad = [r["addr"] for r in t98 if r["form"] != "business"]
    out.append(("C4c", "T98 手写方法 %d 条（机器码）form=business %d 条（serialize/deserialize 没被吞）"
                % (len(t98), len(t98) - len(bad)), bool(t98) and not bad))
    ok &= out[-1][2]
    # C4d：体积闸负对照
    c4d = [r for r in rows if r["st_size"] > DENOM_VOL_CAP and r["form"] != "business"]
    bad = [r["addr"] for r in c4d if r["verdict"].startswith("na:")]
    out.append(("C4d", "宏形态且 st_size>VOL_CAP 的 %d 条里判 na:* 的 %d 条（必须 0）"
                % (len(c4d), len(bad)), not bad and bool(c4d)))
    ok &= out[-1][2]
    # C5：Linux 侧 LOC 复算
    c5 = _denom_linux_selftest(_denom_linux_keys())
    pct = 100.0 * c5["same"] / c5["total"]
    out.append(("C5", "Linux 527 行 LOC 复算 vs boundary_audit：%d/%d = %.1f%%（≥95%% 才算过）"
                % (c5["same"], c5["total"], pct), pct >= 95.0))
    ok &= out[-1][2]
    if verbose:
        for tag, msg, good_ in out:
            print("  %-4s %s %s" % (tag, "✓" if good_ else "✗", msg))
        if c5["detail"]:
            print("       C5 残差 %d 条：" % len(c5["detail"]))
            for va, got, want in c5["detail"][:12]:
                print("         %#010x 复算 %-38s 台账 %s" % (va, got, want))
    return ok, out, c5


# ---------------------------------------------------------------------------
# T110 MANUAL 层（预注册 `fixtures/denom_outside_refresh_plan.txt` §4，**先提交后跑**）
#
#   为什么：`--denom-outside` 原本**没有** MANUAL 层（对比 `--android-census` 有 `T93_MANUAL_NA`）
#   ⇒ 人工裁决一重跑就被冲掉。`docs/06-verification.md` (6-152) 登记的「重跑会把这 13 行冲回 real-missing」
#   **T110 实测证实**（无 MANUAL 重跑：13 行 na:other → real-missing/denom:no-loc）。
#
#   三张表都在判决（L4/L5 = `_denom_verdicts`）**之后**应用，风格与 `T93_MANUAL_NA` 一致：
#   命中数 ≠ 表长、或任一条前置 verdict 不符 ⇒ **直接退出**（不许静默覆盖）。
#   `--no-manual` 复现无 MANUAL 的算式（用于出对照数）。
#
#   T137（任务 `task-127`；判据 `fixtures/denom_refresh2_plan.txt` §1，**先提交后跑**）加的两条：
#     · **C-COLLIDE**：T107 那 13 条的前置 verdict **会随 `src/` 漂移** —— t126 在
#       `src/graphwar_event.rs` 写了 `pub fn serialize/deserialize`（`impl GraphwarEvent`），
#       而 `_denom_ours_lookup` 第 ② 级是**跨模块裸名匹配** ⇒ 11 条别的模块的
#       `_::serialize|deserialize` 被撞成 `implemented-alt`。S1 因此**不是**放水，而是要求
#       「前置要么 real-missing，要么是**可证的**名字碰撞」：命中 fn 必须词法上在自己的 `impl <Ty>` 块内，
#       且 `<Ty>` ≠ 该行 owner 类型。证不出来 ⇒ 仍然红（不许静默覆盖）。
#     · **C-ANCHOR**：锚点**不再写死行号**（T110 的 `"src/graphwar_event.rs:207"` 被 t126 重写文件后失效，
#       就是本轮那条锚点失败）。表里存的是**解析规格**（fn 名 / vaddr 标记 + 必需子串），
#       每次运行从源码重新解析；`ours_src` 写解析出来的行号。fn 不唯一/不存在、标记消失 ⇒ 红。
# ---------------------------------------------------------------------------
DENOM_MANUAL_LAYER = "L1-t107+t110+t137"

# T107（任务 `task-99`；判据 `fixtures/denom_serde_plan.txt` §1，commit cabe0b6）：
#   13 条 = `#[derive(Serialize/Deserialize)]` 的**展开体** —— 不是「原版源码函数」，不该进 X 的分母。
#   T110 独立复核（**不读** T107 的证据 tsv，直接扫 Android 未 strip `.symtab`，脚本见
#   `fixtures/denom_outside_audit_t110.py --serde`）：
#     D1 13/13 是 `<impl serde::ser|de::… for M::T>` trait impl（手写固有方法不带 `<impl … for`）；
#     D2 13/13 的**同一类型**有 serde_derive 硬编码私有名兄弟
#        `…<impl serde::de::Deserialize for M::T>::deserialize::__Visitor|__FieldVisitor|__Field`
#        （只有 `#[derive]` 生成这些私有名；本构建 86 个类型带它）；
#     负对照：T107 C 组两条**手写固有方法** `0x4691a4`/`0x46947c` 不带 `<impl … for` ⇒ D1 不成立、没被吞；
#     全台账 105 条 serde trait impl **全部** D1∧D2 成立（其中 92 条工具已按 `macro-derive` 判 na，
#     漏的恰好这 13 条）⇒ 没有第 14 条。
T107_MANUAL_NA = {
    0x40b834: ("serde-derive", "graphwar_effect_manager::EffectType D2=__FieldVisitor"),
    0x4695ac: ("serde-derive", "graphwar_event::GraphwarEvent D2=__FieldVisitor"),
    0x469c54: ("serde-derive", "graphwar_event::GraphwarEvent D2=__FieldVisitor"),
    0x46b210: ("serde-derive", "graphwar_game_info::GameInfo D2=__Field/__FieldVisitor/__Visitor"),
    0x4981c8: ("serde-derive", "graphwar_mode_manager::FunctionMode D2=__FieldVisitor"),
    0x49849c: ("serde-derive", "graphwar_mode_manager::TimeMode D2=__FieldVisitor"),
    0x498574: ("serde-derive", "graphwar_mode_manager::AxisMode D2=__FieldVisitor"),
    0x498860: ("serde-derive", "graphwar_mode_manager::TimeMode D2=__FieldVisitor"),
    0x4999a0: ("serde-derive", "graphwar_team_manager::GraphwarTeam D2=__FieldVisitor"),
    0x49be14: ("serde-derive", "graphwar_turn_manager::TurnMode D2=__FieldVisitor"),
    0x49c0e8: ("serde-derive", "graphwar_color_manager::GraphwarColor D2=__Visitor"),
    0x4a52f4: ("serde-derive", "graphwar_game_state_manager::GraphwarGameState D2=__FieldVisitor"),
    0x4a53e8: ("serde-derive", "graphwar_game_state_manager::GraphwarGameState D2=__FieldVisitor"),
}

# T110（任务 `task-106`）原有两个例外，现均改为固有方法正对照。
#   格式：addr -> (subclass, 锚点解析规格, 依据)
#   ⚠️ T137 起锚点**不再是 "path:line" 字符串**（写死行号会随每次改文件失效，见本轮那条锚点失败）：
#     ("<path>", "fn", "<fn 名>")                 ⇒ 非注释行里 `fn <名>` 必须**恰好 1 处**（C-ANCHOR）
#     ("<path>", "marker", "<hex>", "<必需子串>"…) ⇒ 同时含标记与全部子串的行取第一处，且其后同文件有 fn
T110_MANUAL_IMPL = {
    0x4693c0: ("no-loc:typed-anchor",
               ("src/graphwar_event.rs", "fn", "make_new_connection_request_event"),
               "0x4693c0 的握手构造与 0x196c60 常量。矩阵映射两个源文件后按固有方法自动命中。"),
    0x4becec: ("no-loc:typed-anchor",
               ("src/backtracer.rs", "fn", "install_panic_log_hook"),
               "原 T106 分层锚点已接入主场景。Linux 0x4b8bd0 的钩子表与 0x4becec "
               "安装的表均经原版执行核对，见 tools/panic_hook_oracle.py。"),
}

# T137 的两个固有方法现为正对照。自动落点、impl 类型和唯一 fn 锚点必须一致。
T137_MANUAL_IMPL = {
    0x4691a4: ("no-loc:typed-anchor",
               ("src/graphwar_event.rs", "fn", "deserialize"),
               "t126 落码：`pub fn GraphwarEvent::deserialize()` 体已复原（`from_utf8` → `serde_json::from_str` "
               "＋两条失败臂 `Utc::now()`/`format!`/`print!`），doc 注释指到 arm64 0x4691a4 / 540 B；"
               "逐位见 `tools/event_codec_oracle.py`，Linux 0x5041b0 读入 1717 条抓包和 103183 条回放事件。与 0x4693c0 同为固有方法"),
    0x46947c: ("no-loc:typed-anchor",
               ("src/graphwar_event.rs", "fn", "serialize"),
               "t126 落码：`pub fn GraphwarEvent::serialize()` 体已复原（= `serde_json::to_vec(self)`，"
               "发送字节与 Linux 0x504500 重编码分开校验，见 tools/event_codec_oracle.py），doc 注释指到 arm64 0x46947c / 304 B；"
               "与 0x4693c0 同为固有方法"),
}

_DENOM_SERDE_IMPL = re.compile(r"<impl\s+serde::(ser|de)::\w+\s+for\s+([A-Za-z0-9_:]+)>")
_DENOM_SERDE_SIB = re.compile(
    r"<impl\s+serde::de::\w+\s+for\s+([A-Za-z0-9_:]+)>\s*::\s*(?:deserialize|serialize)\s*::\s*"
    r"(__Visitor|__FieldVisitor|__Field|__SerdeRenamed)\b")


def _denom_serde_privtypes(dems_all):
    """D2 的索引：{类型全路径: {私有名}}（只对带 serde_derive 私有名的符号建索引）。"""
    out = collections.defaultdict(set)
    for d in dems_all:
        m = _DENOM_SERDE_SIB.search(d)
        if m:
            out[m.group(1)].add(m.group(2))
    return out


# ---- C-COLLIDE 的机制：命中 fn 到底属于哪个 `impl` 块 -------------------------------------
# 预注册 `fixtures/denom_refresh2_plan.txt` §1：alt 命中只有在**证明是跨模块名字碰撞**时才允许被 na 表覆盖。
# 证明 = ① 命中来自 elsewhere 级（elsewhere ⇒ implemented-alt）；② 向上找到最近的 `impl` 头；
#        ③ 花括号深度证明该 fn 词法上就在这个 impl 块内（去行注释后计数，每行累计深度 > 0）；
#        ④ 该 impl 的类型 ≠ 本行 owner。缺任一条 ⇒ 红（不静默放行）。
_DENOM_IMPL_HDR = re.compile(r"^\s*impl(?:\s*<[^>]*>)?\s+(?:[A-Za-z0-9_]+::)*(?P<ty>[A-Za-z0-9_]+)")
_DENOM_FN_DEF = re.compile(r"\bfn\s+([A-Za-z0-9_]+)\s*(?:<|\()")


def _denom_read_src(path):
    full = os.path.join(REPO_ROOT, path)
    if not os.path.exists(full):
        full = os.path.join(ROOT, path)
    with open(full, encoding="utf-8", errors="replace") as source:
        return source.read().splitlines()


def _denom_enclosing_impl(path, lineno):
    """→ (impl 类型 | None, impl 头行号, 词法证明是否成立)。规则见 `_DENOM_IMPL_HDR` 上方的注释。"""
    lines = _denom_read_src(path)
    if not (1 <= lineno <= len(lines)):
        return (None, 0, False)
    for j in range(lineno, 0, -1):                     # 向上找最近的 impl 头
        s = lines[j - 1]
        st = s.lstrip()
        if st.startswith("//") or st.startswith("#["):
            continue
        m = _DENOM_IMPL_HDR.match(s)
        if not m:
            continue
        depth = 0
        ok = True
        for k in range(j, lineno + 1):                 # 花括号深度：从 impl 头到 fn 行，每行累计 > 0
            code = lines[k - 1]
            code = "" if code.lstrip().startswith("//") else code.split("//")[0]
            depth += code.count("{") - code.count("}")
            if depth <= 0:
                ok = False
        return (m.group("ty"), j, ok)
    return (None, 0, False)


def _denom_resolve_anchor(a, spec):
    """C-ANCHOR：把锚点**解析规格**变成 `path:line`（每次运行时从源码解析，不写死行号）。

    规格两种（见 `T110_MANUAL_IMPL` 上方的注释）：
      ("<path>", "fn", "<fn 名>")                  ⇒ 非注释行里该 fn 必须**恰好 1 处**
      ("<path>", "marker", "<hex>", "<必需子串>"…)  ⇒ 同时含标记与全部子串的行取第一处，且其后同文件有 fn
    返回 (anchor_str | None, 细节 dict | None, 错误 | None)。
    """
    path = spec[0]
    full = os.path.join(REPO_ROOT, path)
    if not os.path.exists(full):
        full = os.path.join(ROOT, path)
    if not os.path.exists(full):
        return (None, None, "锚点文件不存在：%s" % path)
    lines = _denom_read_src(path)
    kind = spec[1]
    if kind == "fn":
        name = spec[2]
        pat = re.compile(r"\bfn\s+" + re.escape(name) + r"\s*(?:<|\()")
        hits = [i for i, t in enumerate(lines, 1)
                if not t.lstrip().startswith("//") and not t.lstrip().startswith("#[")
                and pat.search(t)]
        if not hits:
            return (None, None, "%s 里找不到 `fn %s` 定义（锚点已失效，须重判）" % (path, name))
        if len(hits) > 1:
            return (None, None, "%s 里 `fn %s` 有 %d 处（%s）⇒ 锚点歧义，不许猜"
                    % (path, name, len(hits), hits))
        return ("%s:%d" % (path, hits[0]), {"lines": hits}, None)
    if kind == "marker":
        hexmark = "%06x" % a
        needles = [x for x in spec[2:]]
        cand = [i for i, t in enumerate(lines, 1)
                if hexmark in t.lower() and all(nd in t for nd in needles)]
        if not cand:
            return (None, None, "%s 里找不到同时含 %s 与 %r 的行（锚点已失效，须重判）"
                    % (path, hexmark, needles))
        i = cand[0]
        if not any(_DENOM_FN_DEF.search(t) and not t.lstrip().startswith("//")
                   for t in lines[i:]):
            return (None, None, "%s:%d 之后同文件没有任何 fn 定义（分层落码证据不成立）" % (path, i))
        return ("%s:%d" % (path, i), {"lines": cand}, None)
    return (None, None, "未知锚点规格 kind=%r" % (kind,))


def _denom_manual_check(rows, by_verdict, dems_all):
    """自校验（T110 §4.1/§4.2 的 S1–S3 + T137 的 C-COLLIDE / C-ANCHOR）。

    返回 (errs, anchors, collisions)：
      anchors    = {addr: "path:line"}（运行时解析出来的锚点，写进台账 ours_src）
      collisions = {addr: 一句话证据}（T107 那 13 条里前置 verdict 漂移成 alt 的行，逐条给碰撞证据）
    """
    errs, anchors, collisions = [], {}, {}
    priv = _denom_serde_privtypes(dems_all)
    for a in T107_MANUAL_NA:
        r = by_verdict.get(a)
        if r is None:
            errs.append("%#x 不在 G 里" % a)
            continue
        if r["verdict"] == "real-missing/denom:no-loc":
            pass                                    # S1 原样：前置是 real-missing
        elif r["verdict"] == "implemented-alt/denom:no-loc":
            # C-COLLIDE：证明"这条 alt 命中是跨模块裸名碰撞"，不是落码。
            #   ⚠️ 比较对象**不能**用 `r["ident"][1]`（owner）：trait impl 的 owner 恒为 `_`
            #   （`<模块>::_::<impl …>::method`）⇒ `ty != owner` 会恒真 = 白放行。见 plan §8-E1。
            #   正确对象 = 反解符号里 `<impl serde::… for M::T>` 的 **T**（`_DENOM_SERDE_IMPL` 的第 2 组）。
            m0 = _DENOM_SERDE_IMPL.search(r["d"])
            want_ty = m0.group(2).rpartition("::")[2] if m0 else None
            hit = r.get("ours_hint") or ""
            path, _, line = hit.rpartition(":")
            if r.get("ours_how") != "elsewhere" or not path or not line.isdigit():
                errs.append("%#x 前置 verdict=%s 但命中不是 elsewhere 级（ours_how=%s, hit=%r）⇒ C-COLLIDE(a) 不成立"
                            % (a, r["verdict"], r.get("ours_how"), hit))
            elif not want_ty:
                errs.append("%#x 前置 verdict=%s，但符号里反解不出 `<impl serde::… for M::T>` 的 T ⇒ C-COLLIDE(d) 无法判定"
                            % (a, r["verdict"]))
            else:
                ty, impl_line, proven = _denom_enclosing_impl(path, int(line))
                if not proven:
                    errs.append("%#x 前置 verdict=%s 的命中 %s 无法证明它的 fn 在该 impl 块内 ⇒ C-COLLIDE(c) 不成立"
                                % (a, r["verdict"], hit))
                elif ty == want_ty:
                    errs.append("%#x 前置 verdict=%s 的命中 %s 属于 `impl %s` = 本行 serde impl 的类型 ⇒ "
                                "不是碰撞、是同一类型，必须重判（不许当 na）"
                                % (a, r["verdict"], hit, ty))
                else:
                    collisions[a] = ("命中 %s 在 `impl %s` 内（头 :%d，词法证明 depth>0），"
                                     "而本行是 `impl serde::… for %s`（类型 %s）⇒ 跨模块裸名碰撞"
                                     % (hit, ty, impl_line, m0.group(2), want_ty))
        else:
            errs.append("%#x 前置 verdict 应为 real-missing/denom:no-loc **或**可证的 implemented-alt，实为 %s"
                        % (a, r["verdict"]))
        m = _DENOM_SERDE_IMPL.search(r["d"])
        if not m:
            errs.append("%#x S2(D1) 符号不是 `<impl serde::… for …>` trait impl：%s" % (a, r["d"][:80]))
        elif not priv.get(m.group(2)):
            errs.append("%#x S3(D2) 类型 %s 没有 serde_derive 私有名兄弟" % (a, m.group(2)))
    for tag, table in (("T110", T110_MANUAL_IMPL), ("T137", T137_MANUAL_IMPL)):
        for a, (sub, spec, _why) in table.items():
            r = by_verdict.get(a)
            if r is None:
                errs.append("%#x 不在 G 里" % a)
                continue
            expected = ("implemented/denom:no-loc" if sub == "no-loc:typed-anchor"
                        else "real-missing/denom:no-loc")
            if r["verdict"] != expected:
                errs.append("%#x（%s 表）前置 verdict 应为 %s，实为 %s"
                            % (a, tag, expected, r["verdict"]))
            anchor, detail, err = _denom_resolve_anchor(a, spec)
            if err:
                errs.append("%#x（%s 表）C-ANCHOR 失败：%s" % (a, tag, err))
                continue
            anchors[a] = anchor
            if sub == "no-loc:typed-anchor":
                owner = (("backtracer", "Backtracer") if a == 0x4becec else
                         ("graphwar_event", "GraphwarEvent"))
                if (r.get("ours_how") != "own-module" or r.get("ours_hint") != anchor
                        or r["ident"][:2] != owner):
                    errs.append("%#x（%s 表）固有方法的自动落点 %r 与锚点 %s 不一致"
                                % (a, tag, r.get("ours_hint"), anchor))
                if spec[1] != "fn" or spec[2] != r["ident"][2]:
                    errs.append("%#x（%s 表）锚点 fn 名 %r 与台账 method %r 不符"
                                % (a, tag, spec[2] if spec[1] == "fn" else spec, r["ident"][2]))
            elif sub == "no-loc:layered":
                if spec[1] != "marker":
                    errs.append("%#x（%s 表）layered 锚点必须是 marker 规格" % (a, tag))
                elif len(detail["lines"]) > 1:
                    # 多处引用不是错，只提示：取第一处（T110 plan §9-E1 的放宽判据仍是"含标记 + 其后有 fn"）
                    pass
            else:
                errs.append("%#x（%s 表）未知 subclass %s" % (a, tag, sub))
    return errs, anchors, collisions


def apply_denom_manual(rows, by_verdict, dems_all, verbose=True):
    """把三张人工表落到 `rows` 上（**在 L4/L5 之后**）。

    返回 (changes, collisions)：changes = [(addr, 原值, 新值, subclass, 依据, 表名)] 供留痕。
    """
    errs, anchors, collisions = _denom_manual_check(rows, by_verdict, dems_all)
    if errs:
        raise SystemExit("A.6/T110/T137 MANUAL 层自校验失败（%d 条）：\n  - %s"
                         % (len(errs), "\n  - ".join(errs)))
    changes = []
    for r in rows:
        a = r["addr"]
        if a in T107_MANUAL_NA:
            sub, why = T107_MANUAL_NA[a]
            pre = r["verdict"]
            r["verdict"], r["subclass"] = "na:other", sub
            r["layer"] = DENOM_MANUAL_LAYER
            extra = ""
            if a in collisions:                 # 前置漂移成 alt 的行：碰撞证据写进 note，ours_src 清空
                extra = ("；⚠️ 今日重算把本行判成 implemented-alt，经 C-COLLIDE 证明是**名字碰撞**"
                         "（%s），不是落码 ⇒ 仍判 na，ours_src 清空" % collisions[a])
                r.pop("ours_hint", None)
            r["note"] = ("T107 裁决 + T110 独立复核（%s）：serde derive 展开体，源码层没有独立手写 fn "
                         "⇒ 不算「原版源码函数」，不进 X 的分母%s" % (why, extra))
            changes.append((a, pre, r["verdict"], sub, why, "T107"))
        elif a in T110_MANUAL_IMPL:
            sub, _spec, why = T110_MANUAL_IMPL[a]
            pre = r["verdict"]
            r["verdict"], r["subclass"], r["ours_hint"] = "implemented/denom:no-loc", sub, anchors[a]
            r["layer"] = DENOM_MANUAL_LAYER
            r["note"] = "T110 落码核对（%s，锚点 %s 运行时解析）：%s" % (sub, anchors[a], why)
            changes.append((a, pre, r["verdict"], sub, why, "T110"))
        elif a in T137_MANUAL_IMPL:
            sub, _spec, why = T137_MANUAL_IMPL[a]
            pre = r["verdict"]
            r["verdict"], r["subclass"], r["ours_hint"] = "implemented/denom:no-loc", sub, anchors[a]
            r["layer"] = DENOM_MANUAL_LAYER
            r["note"] = "T137 落码核对（%s，锚点 %s 运行时解析）：%s" % (sub, anchors[a], why)
            changes.append((a, pre, r["verdict"], sub, why, "T137"))
    n_exp = len(T107_MANUAL_NA) + len(T110_MANUAL_IMPL) + len(T137_MANUAL_IMPL)
    if len(changes) != n_exp:
        raise SystemExit("MANUAL 层只命中 %d/%d 行" % (len(changes), n_exp))
    if verbose:
        print("\n=== MANUAL 层（%s；L4/L5 之后应用；--no-manual 可关）===" % DENOM_MANUAL_LAYER)
        print("  T107_MANUAL_NA   %2d 条 → na:other/serde-derive（S1/S2/S3 全过；其中 %d 条前置 verdict"
              " 漂移成 implemented-alt，已由 C-COLLIDE 逐条证伪）"
              % (len(T107_MANUAL_NA), len(collisions)))
        print("  T110_MANUAL_IMPL %2d 条 → implemented/denom:no-loc（S1 + C-ANCHOR 运行时解析）"
              % len(T110_MANUAL_IMPL))
        print("  T137_MANUAL_IMPL %2d 条 → implemented/denom:no-loc（S1 + C-ANCHOR 运行时解析）"
              % len(T137_MANUAL_IMPL))
    return changes, collisions


def _denom_out(target):
    """写出口：str ⇒ 真的写文件；file-like ⇒ 直接用它（`--check-ledger` 渲染到内存，**不写文件**）。"""
    if hasattr(target, "write"):
        return contextlib.nullcontext(target)
    return open(target, "w", encoding="utf-8")


def cmd_denom_outside(argv=None):
    """`--denom-outside`：跑 C0–C5 → 全量判决 → （可选）MANUAL 层 → 写 `fixtures/denom_outside.tsv`。"""
    control_only = bool(getattr(argv, "control_only", False))
    use_manual = not bool(getattr(argv, "no_manual", False))
    print("=== T105 分母外量化（预注册 fixtures/denom_outside_plan.txt）")
    side, by, size, nxt, addrs = _denom_android()
    dems = _denom_demangle(by, addrs)
    lin = _denom_linux_keys()
    print("  G = %d 条机器码；L527 = %d 行" % (len(addrs), len(lin)))
    print("\n=== 全量特征抽取（LOC / rel32 / slot）…", flush=True)
    feats = _denom_android_feats(side, {va: size[va] for va in addrs})
    bl = _denom_arm64_callsites(side)
    rel = _denom_relative_addends(side.elf)
    own_idx, all_idx = _denom_ours_index()
    rows = _denom_classify(side, by, size, nxt, addrs, dems, feats, bl, rel, lin,
                          own_idx, all_idx)
    rows, grp_loc, grp_ours = _denom_verdicts(rows, own_idx, all_idx)
    by_verdict = {r["addr"]: r for r in rows}

    print("\n=== 正/负对照（预注册 §5；**MANUAL 层之前**，验的是工具自己的机器）")
    ok, ctl, c5 = _denom_control(rows, by_verdict)
    if not ok:
        print("\n✗ 对照未全过 ⇒ 按预注册 **不写文件**、不出全量数。")
        return 2

    # ---- MANUAL 层（T107+T110+T137；判决之后、计数之前）----
    manual_changes, manual_collisions = [], {}
    if use_manual:
        dems_all = [d for vs in dems.values() for d in vs]
        manual_changes, manual_collisions = apply_denom_manual(rows, by_verdict, dems_all)
    else:
        print("\n（--no-manual：不应用 T107/T110/T137 人工表 ⇒ 复现无 MANUAL 的算式）")

    # 判词是预注册的检索口径。判词及其正负对照完成后，独立核验 ours_src。
    owners = _denom_resolve_owners(rows, own_idx)
    owner_summary = "按源码组复核归属：" + " / ".join("%s %d" % item for item in sorted(owners.items()))
    print("   " + owner_summary)

    # ---- 计数 ----
    groups = collections.defaultdict(list)
    for r in rows:
        groups[r["ident"]].append(r)
    agg = collections.Counter(r["verdict"] for r in rows)
    form_mat = collections.Counter((r["form"], r["verdict"]) for r in rows)

    # 组级判定用 **form=business 的实例**（闭包实例按 §2.4 归父，不单独算源码函数；
    # 它们可能是 na:other/closure-in-fn，但父函数仍是 denom:no-loc 的一个源码函数）
    def grp_of(prefix):
        out = {}
        for k, v in groups.items():
            bs = [x for x in v if x["form"] == "business"]
            if bs and all(x["verdict"] == prefix + "/denom:no-loc" for x in bs):
                out[k] = bs                    # 只保留 business 实例（= 该源码函数的机器码）
        return out
    g_miss, g_impl, g_alt, g_scaf = (grp_of("real-missing"), grp_of("implemented"),
                                     grp_of("implemented-alt"), grp_of("scaffold-only"))
    x_total = len(g_miss) + len(g_impl) + len(g_alt) + len(g_scaf)
    x_mc = sum(len(v) for v in list(g_miss.values()) + list(g_impl.values())
               + list(g_alt.values()) + list(g_scaf.values()))
    mixed_form = sum(1 for k, v in groups.items()
                     if len([x for x in v if x["form"] == "business"]) != len(v))
    per_mod = collections.Counter()
    per_mod_mc = collections.Counter()
    per_mod_impl = collections.Counter()
    for k, v in list(g_miss.items()) + list(g_impl.items()) + list(g_alt.items()) + list(g_scaf.items()):
        per_mod[k[0]] += 1
        per_mod_mc[k[0]] += len(v)
        if k in g_impl or k in g_alt:
            per_mod_impl[k[0]] += 1
    print("\n=== 计数（机器码 %d / 源码组 %d）" % (len(rows), len(groups)))
    for k, v in sorted(agg.items()):
        print("   %-34s %d" % (k, v))
    print("\n   form × verdict：")
    for (f, v), n in sorted(form_mat.items()):
        print("     %-14s %-34s %4d" % (f, v, n))
    print("\n   **Android 无项目行号的源码组 X = %d**（机器码 %d）："
          "real-missing(未命中) %d / implemented(本模块含人工裁决) %d / implemented-alt(跨模块弱匹配) %d / scaffold-only %d"
          % (x_total, x_mc, len(g_miss), len(g_impl), len(g_alt), len(g_scaf)))
    # mixed 组灵敏度
    mixed = sum(1 for v in groups.values()
                if any(x["game"] for x in v) and any(not x["game"] for x in v))
    print("   混合组（同组部分实例有 game 键）%d 组 ⇒ 若改「全部实例有键才算 in」，X 最多再涨 %d"
          % (mixed, mixed))
    print("   另有 %d 组的组内混着 `closure` 实例（按 §2.4 归父，不单独算源码函数）" % mixed_form)

    if control_only:
        print("\n（--control-only：不写文件）")
        return 0

    # ---- 写 TSV ----
    head = []
    head.append("denom_outside.tsv —— T105：Android 源码组与项目行号，供 Linux 归属表扩展口径使用（do not edit）")
    head.append("重算：$PY tools/global_triage.py --denom-outside   判据：fixtures/denom_outside_plan.txt（预注册，commit 342b534）")
    head.append("地址口径：ELF vaddr（RVA）。android_addr = **Android 2.0.60 arm64**；linux 侧只出现在 linux_pair 列的 K/N-join 里")
    head.append("来源：Android = .reference/steam/android-2.0.60/libgraphwarrust.so（未 strip，sha256 8a612e95…54df）")
    head.append("      Linux   = .reference/steam/2026-08-28/libgraphwarrust.so（stripped，sha256 9a538115…b187）")
    head.append("G = Android .text 内任一 .symtab 名含 graphwarrust 的地址（本表 %d 行）；L527 = fixtures/boundary_audit.tsv 的 527 行" % len(rows))
    head.append("判据（预注册 §2）：形态 → 类别（na:* 要求 st_size ≤ VOL_CAP 0x800，超限降 unknown/volume-gate）；")
    head.append("  2.0.60 项目键限 src/<文件>.rs，Godot 生成文件的键计入 other_loc（修订见 denom_outside_plan.txt）")
    head.append("  business 再按**组级**判：组内任一条体内有**游戏** panic::Location 键 ⇒ denom:in；全组无 ⇒ denom:no-loc；")
    head.append("  源码组 = (module, owner, method) 抹泛型实参/抹 h<hash>/closure 归父 ⇒ 同组多条机器码 = 1 个源码函数。")
    head.append("列：android_addr | st_size | real_span | module | owner | method | form | n_sym | game_loc | other_loc")
    head.append("    | rel32 | slot | linux_pair | verdict | subclass | src_fn_group | ours_src | evidence | note")
    head.append("  st_size = .symtab 的 st_size（T101 §149：会被重叠符号骗）；real_span = min(st_size, 下一个 FUNC − 本地址)，**只入表不进判决**")
    head.append("  game_loc = Android 侧命中的**游戏** Location 键（basename:line）；other_loc = std/godot/第三方键（不是游戏键）")
    head.append("  rel32 = 全 .text 里 bl 直呼本地址的调用点条数；slot = .rela.dyn 的 R_AARCH64_RELATIVE addend == 本地址的条数（T89 口径，只入表）")
    head.append("  linux_pair 三态：K-join:<linux vaddr>（(file,line) 键集相交 = 观测同源）/ N-join:<linux vaddr>（源码身份名相等 = 推断）")
    head.append("                  / —(L空)（无任何跨构建键 —— 不是\"没有对应函数\"，是\"冻结夹具证不到对应\"）")
    head.append("  evidence：Android 未命中项目行号为观测。Linux 的行号、入口和行为需独立查证，见 global_triage_entries.tsv 等。")
    head.append("计数（机器码 %d / 源码组 %d）：" % (len(rows), len(groups)))
    for k, v in sorted(agg.items()):
        head.append("  %-34s %d" % (k, v))
    head.append("**Android 无项目行号的 X = %d 个源码组 / %d 条机器码**：" % (x_total, x_mc))
    head.append("  real-missing(未命中) %d 组 / %d 条｜implemented(本模块含人工裁决) %d 组 / %d 条｜implemented-alt(跨模块同名, 弱证据) %d 组 / %d 条｜scaffold-only %d 组 / %d 条"
                % (len(g_miss), sum(len(v) for v in g_miss.values()),
                   len(g_impl), sum(len(v) for v in g_impl.values()),
                   len(g_alt), sum(len(v) for v in g_alt.values()),
                   len(g_scaf), sum(len(v) for v in g_scaf.values())))
    head.append("verdict 保留 T105 同名检索与 MANUAL 裁决。implemented-alt 仅跨模块同名，均不证明行为。")
    head.append(owner_summary)
    head.append("X 的 subclass 区分固有方法、trait 方法、自由函数、人工类型锚点、分层实现与待核查。")
    head.append("ours_src 只列本模块唯一词法匹配或人工分层锚点。review 留空，不据此认定缺实现。")
    head.append("MANUAL 层（T110 新增 + T137 扩）：%s；本轮%s应用（T107_MANUAL_NA 13 条 + "
                "T110_MANUAL_IMPL 2 条 + T137_MANUAL_IMPL 2 条，逐行留痕见文件尾 §MANUAL-T110 / §MANUAL-T137；"
                "关掉用 --no-manual）"
                % (DENOM_MANUAL_LAYER, "" if use_manual else "**未**"))
    head.append("锚点（T137）：MANUAL 表的 ours_src **不是写死行号**，是每次运行从源码解析出来的"
                "（C-ANCHOR：fn 名唯一解析 / vaddr 标记+必需子串）⇒ 改源码不会再让锚点检查变红。")
    head.append("新鲜度闸（T137）：`$PY tools/global_triage.py --denom-outside --check-ledger`"
                "（只读：重算后与**本文件**逐字节比，不一致 rc=2 并逐行点名）")
    head.append("正/负对照（本轮实跑，全过；**MANUAL 层之前**）：")
    for tag, msg, good_ in ctl:
        head.append("  %-4s %s %s" % (tag, "✓" if good_ else "✗", msg))
    head.append("按模块（X 组数 / 机器码 / T105 含人工裁决的命中组数）：")
    for m, n in per_mod.most_common():
        head.append("  %-34s %3d 组 / %4d 条 / 命中 %d" % (m, n, per_mod_mc[m], per_mod_impl[m]))
    lineno = {}                                 # addr -> 本表里的**行号**（留痕用）
    out_target = getattr(argv, "out_path", None) or DENOM_TSV
    with _denom_out(out_target) as fh:
        for ln in head:
            fh.write("# " + ln + "\n")
        fh.write("android_addr\tst_size\treal_span\tmodule\towner\tmethod\tform\tn_sym\tgame_loc"
                 "\tother_loc\trel32\tslot\tlinux_pair\tverdict\tsubclass\tsrc_fn_group\tours_src"
                 "\tevidence\tnote\n")
        n_head = len(head) + 1                  # = 列头行的行号；数据行从 n_head+1 起
        for i, r in enumerate(sorted(rows, key=lambda x: x["addr"]), 1):
            lineno[r["addr"]] = n_head + i
            if r["k_join"]:
                pair = "K-join:" + ";".join("0x%06x" % x for x in r["k_join"])
            elif r["n_join"]:
                pair = "N-join:" + ";".join("0x%06x" % x for x in r["n_join"])
            else:
                pair = "—(L空)"
            mod, own, meth = r["ident"]
            ev = "观测:gameLOC=%d" % len(r["game"])
            if r["verdict"].endswith("denom:no-loc"):
                ev += "；推断:Linux 侧无键可证"
            fh.write("\t".join([
                "0x%06x" % r["addr"], str(r["st_size"]), str(r["real_span"]),
                mod, own, meth, r["form"], str(r["n_sym"]),
                ",".join(r["game"]) or "0", ",".join(r["other"]) or "0",
                str(r["rel32"]), str(r["slot"]), pair, r["verdict"], r["subclass"],
                "%s::%s::%s" % (mod, own, meth), r.get("ours_hint") or "—",
                ev, r.get("note", ""),
            ]) + "\n")
        # ---- §MANUAL-T110 改判留痕（**逐行**：行号 | vaddr | 原值 | 新值 | 依据）----
        if manual_changes:
            bychange = {c[0]: c for c in manual_changes}
            fh.write("\n" + "# " + "=" * 76 + "\n")
            fh.write("# §MANUAL-T110 改判留痕 —— 经 lead 授权的台账刷新（本文件头原写 do not edit）\n")
            fh.write("# " + "=" * 76 + "\n")
            fh.write("# 出处：任务 T110（`task-106`，分支 agent/ledger-audit）；预注册 "
                     "fixtures/denom_outside_refresh_plan.txt（**先提交后跑**）\n")
            fh.write("# 判据：plan §1 的 C-IMPL-2 / C-IMPL-3（落码核对）+ C-NA（serde derive 独立复核）\n")
            fh.write("# 机制：以下是**人工表**（tools/global_triage.py::T107_MANUAL_NA / T110_MANUAL_IMPL），"
                     "在 L4/L5 判决之后应用；\n")
            fh.write("#      自校验不过就整体退出（不静默覆盖）；`--no-manual` 可复现无 MANUAL 的算式。\n")
            fh.write("# 格式：台账行号 | android vaddr | 原值 | 新值 | 依据\n")
            fh.write("# ---- A 组：T107_MANUAL_NA（13 行 / 11 组）= serde derive 展开体 ⇒ na:other/serde-derive ----\n")
            for a in sorted(T107_MANUAL_NA):
                if a not in bychange:
                    continue
                _p, pre, post, sub, why, _t = bychange[a]
                drift = ""
                if a in manual_collisions:
                    drift = "；⚠️ T137 记：前置 verdict 今日漂移成 implemented-alt，经 C-COLLIDE 证伪为名字碰撞（%s）" % manual_collisions[a]
                fh.write("# L%d\t0x%06x\t%s\t%s（subclass=%s）\tP1 trait impl（`<impl serde::… for M::T>`）+ "
                         "P2 同类型 serde_derive 私有名兄弟（%s）+ T110 独立扫 .symtab 复算：105 条 serde trait impl "
                         "全部 D1∧D2 成立，缺的恰好这 13 条%s\n" % (lineno[a], a, pre, post, sub, why, drift))
            fh.write("# ---- B 组：T110_MANUAL_IMPL（2 行 / 2 组）= 事件构造和 panic 钩子固有方法正对照 ----\n")
            for a in sorted(T110_MANUAL_IMPL):
                if a not in bychange:
                    continue
                _p, pre, post, sub, why, _t = bychange[a]
                fh.write("# L%d\t0x%06x\t%s\t%s（subclass=%s，ours_src=%s 运行时解析）\t%s\n"
                         % (lineno[a], a, pre, post, sub, by_verdict[a].get("ours_hint"), why))
            fh.write("# ---- C 组：口径后果 ----\n")
            fh.write("# X 不变（落码不改变分母）：%d 组 / %d 条机器码；real-missing %d 组 / %d 条、"
                     "implemented %d 组 / %d 条、implemented-alt %d 组 / %d 条\n"
                     % (x_total, x_mc, len(g_miss), sum(len(v) for v in g_miss.values()),
                        len(g_impl), sum(len(v) for v in g_impl.values()),
                        len(g_alt), sum(len(v) for v in g_alt.values())))
            fh.write("# D 口径分母 = 527 + X = %d（`tools/function_coverage.py --stats` 的第四口径 D）；"
                     "A/B/B′ 的分母 527/438/445 一个都不动。\n" % (527 + x_total))
            # ---- §MANUAL-T137（碰撞裁决 + T137_MANUAL_IMPL + 口径后果）----
            fh.write("\n" + "# " + "=" * 76 + "\n")
            fh.write("# §MANUAL-T137 改判留痕 —— T137（`task-127`，分支 agent/denom-refresh2）\n")
            fh.write("# " + "=" * 76 + "\n")
            fh.write("# 出处：预注册 fixtures/denom_refresh2_plan.txt（**先提交后跑**，commit 见该文件 git log）\n")
            fh.write("# 触发：重跑被自校验拒绝 12 条 = 11 条「前置 verdict 应为 real-missing，实为 "
                     "implemented-alt」+ 1 条锚点漂移（0x4693c0 的写死 :207 已不是定义行）\n")
            fh.write("# 裁决一（11 条）：T107 的 na 裁决**仍然成立**；今日的 implemented-alt 是**跨模块裸名碰撞**\n")
            fh.write("#   （t126 在 src/graphwar_event.rs 写了 pub fn serialize/deserialize，工具第 ② 级按裸名匹配）。\n")
            fh.write("#   新增 C-COLLIDE 判据：命中 fn 必须词法上在自己的 impl 块内、且 impl 类型 ≠ 本行 owner。\n")
            fh.write("#   修的是**比较逻辑**（S1 从「必须 real-missing」放宽到「real-missing 或可证碰撞」），\n")
            fh.write("#   na 表 13 条一条没减、S2(D1)/S3(D2) 一道没删。逐行碰撞证据：\n")
            for a in sorted(manual_collisions):
                _p, pre, post, sub, _why, _t = bychange[a]
                fh.write("# C%d\t0x%06x\t%s\t%s（subclass=%s）\t%s\n"
                         % (lineno[a], a, pre, post, sub, manual_collisions[a]))
            fh.write("# 裁决二（锚点）：T110 的 C-IMPL-2 结论仍成立（体在），错在**把行号写死** ⇒ C-ANCHOR：\n")
            fh.write("#   锚点规格改为「fn 名唯一解析 / vaddr 标记+必需子串」，行号每次运行时重算。\n")
            fh.write("# ---- D 组：T137_MANUAL_IMPL（2 行 / 2 组）= t126 落码的固有方法（按 impl 自动命中并核对锚点）----\n")
            for a in sorted(T137_MANUAL_IMPL):
                if a not in bychange:
                    continue
                _p, pre, post, sub, why, _t = bychange[a]
                fh.write("# L%d\t0x%06x\t%s\t%s（subclass=%s，ours_src=%s 运行时解析）\t%s\n"
                         % (lineno[a], a, pre, post, sub, by_verdict[a].get("ours_hint"), why))
            fh.write("# ---- E 组：T137 口径后果（与 T110 的 C 组同一口径，改后读数）----\n")
            fh.write("# X = %d 组 / %d 条机器码（**不变**）：real-missing %d 组 / %d 条、implemented %d 组 / %d 条、"
                     "implemented-alt %d 组 / %d 条、scaffold-only %d 组 / %d 条\n"
                     % (x_total, x_mc, len(g_miss), sum(len(v) for v in g_miss.values()),
                        len(g_impl), sum(len(v) for v in g_impl.values()),
                        len(g_alt), sum(len(v) for v in g_alt.values()),
                        len(g_scaf), sum(len(v) for v in g_scaf.values())))
            fh.write("# D_A 分母 = 527 + X = %d（X 改前改后都是 %d ⇒ **D_A 分母没变**）。\n"
                     % (527 + x_total, x_total))
            fh.write("# docs/06 §29。事件模块同时映射主枚举与编号表。固有方法按所属类型命中，\n")
            fh.write("#   T110/T137 的 3 个事件锚点及 1 个 panic 钩子均核对自动落点。两个同名 serde 展开体仍须通过 D1 与 D2。\n")
    if hasattr(out_target, "write"):
        print("\n（--check-ledger：渲染到内存 %d 行，**不写文件**）" % len(rows))
    else:
        print("\n写出 %s（%d 行）" % (out_target, len(rows)))
    return 0


def _denom_grid(text):
    """解析台账文本 → (注释头行数, {addr: (台账行号, {列名: 值})})。只给 `--check-ledger` 逐行点名用。"""
    head_n, cols, rows = 0, None, {}
    for i, ln in enumerate(text.splitlines(), 1):
        if ln.startswith("#"):
            head_n += 1
            continue
        p = ln.split("\t")
        if p and p[0] == "android_addr":
            cols = p
            continue
        if cols and p and p[0].startswith("0x"):
            rows[p[0]] = (i, dict(zip(cols, p)))
    return head_n, rows


def cmd_denom_check_ledger(argv=None):
    """`--denom-outside --check-ledger`：**只读**的新鲜度闸（T137；接进 `tools/merge_check.py` 四件套）。

    重算整份台账 → 与已入库的 `fixtures/denom_outside.tsv` **逐行**比 → rc=0（一致）/ rc=2（过期/坏）。
    约束（前置由 lead 定，见 `fixtures/denom_refresh2_plan.txt` §4）：
      · **只读**：渲染到内存，不写任何仓库文件；
      · **幂等**：同一棵树上连跑两次，stdout 与 rc 逐字节相同；
      · **点名**：不一致时逐行打印「台账行号 | vaddr | 字段 | 旧值 → 新值」，并给修法。
    """
    ref = DENOM_TSV
    if not os.path.exists(ref):
        print("✗ 台账不存在：%s\n  先跑：$PY tools/global_triage.py --denom-outside"
              % os.path.relpath(ref, ROOT))
        return 2
    with open(ref, encoding="utf-8") as stream:
        old_text = stream.read()
    buf = io.StringIO()
    sub = argparse.Namespace(**vars(argv))
    sub.out_path = buf
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink):
        rc = cmd_denom_outside(sub)
    if rc != 0:
        print("✗ 重算本身失败（rc=%d）⇒ 台账不可信，先按下面的报错修工具/源码" % rc)
        for ln in sink.getvalue().splitlines()[-20:]:
            print("   " + ln)
        return 2
    new_text = buf.getvalue()
    if new_text == old_text:
        print("✓ denom_outside 台账无需更新（--check-ledger：重算与已入库台账逐字节相同，%d 行）"
              % new_text.count("\n"))
        print("  只读：没有写任何文件；判据 = 预注册 fixtures/denom_refresh2_plan.txt §4")
        return 0
    # ---- 不一致：逐行 / 逐字段点名 ----
    _oh, old_rows = _denom_grid(old_text)
    _nh, new_rows = _denom_grid(new_text)
    diffs = []
    chg = collections.Counter()
    for a in sorted(set(old_rows) | set(new_rows), key=lambda x: int(x, 16)):
        o = old_rows.get(a)
        n = new_rows.get(a)
        if o is None or n is None:
            diffs.append((a, 0, "整行", "缺失" if o is None else "存在", "缺失" if n is None else "存在"))
            continue
        oi, od = o
        ni, nd = n
        if od.get("verdict") != nd.get("verdict"):
            chg["%s → %s" % (od.get("verdict"), nd.get("verdict"))] += 1
        for k in dict.fromkeys([*od, *nd]):
            if od.get(k) != nd.get(k):
                before, after = od.get(k, "〈缺列〉"), nd.get(k, "〈缺列〉")
                # Long Location lists often have the same first hundred characters.
                common = len(os.path.commonprefix([before, after]))
                start = max(0, common - 24)
                prefix = "…" if start else ""
                diffs.append((a, oi, k, prefix + before[start:start + 110], prefix + after[start:start + 110]))
    if not diffs:
        # Headers, comments, line order and trailing newlines also belong to the ledger.
        common = len(os.path.commonprefix([old_text, new_text]))
        line = old_text.count("\n", 0, common) + 1
        diffs.append(("—", line, "文本", repr(old_text[common:common + 70]), repr(new_text[common:common + 70])))
    print("✗ denom_outside 台账**已过期**：重算结果与已入库 fixtures/denom_outside.tsv 不一致")
    print("  差异行 %d 条（verdict 变化 %d 条）；差异字段 %d 处"
          % (len({d[0] for d in diffs}), sum(chg.values()), len(diffs)))
    for k, v in chg.most_common(8):
        print("    verdict 变化：%-62s %d 条" % (k, v))
    print("  逐行点名（最多 20 条；格式 = 台账行号 | vaddr | 字段 | 已入库 → 重算）：")
    for a, ln, k, ov, nv in diffs[:20]:
        print("    L%-5d %s  %-12s %s → %s" % (ln, a, k, ov, nv))
    if len(diffs) > 20:
        print("    …还有 %d 处未列出" % (len(diffs) - 20))
    print("  修法（**改了分母外实现的分支必须在本分支重跑并提交台账**，这是纪律不是环境问题）：")
    print("    $PY re/tools/global_triage.py --denom-outside      # 重新生成 re/fixtures/denom_outside.tsv 并提交")
    print("  判据 / 为什么要闸：fixtures/denom_refresh2_plan.txt §4 + docs/06-verification.md (6-180)")
    return 2


def load_noloc_counts():
    """读 `fixtures/denom_outside.tsv` → {module(.rs 后缀): 分母外源码函数数}。

    缺文件返回 None（调用方按"没有这列"处理，**不猜测、不静默填 0**）。
    """
    if not os.path.exists(DENOM_TSV):
        return None
    groups = {}
    for ln in open(DENOM_TSV, encoding="utf-8"):
        if ln.startswith("#"):
            continue
        p = ln.rstrip("\n").split("\t")
        if p[0] == "android_addr" or not p[0].startswith("0x"):
            continue
        if not p[13].endswith("denom:no-loc"):
            continue
        groups[p[15]] = p[3]
    cnt = collections.Counter(groups.values())
    return {m + ".rs": n for m, n in cnt.items()}


# ---------------------------------------------------------------------------
# 单条取证 / 抽样
# ---------------------------------------------------------------------------
def cmd_dump(addrs):
    ctx, starts, data = build_index(verbose=False)
    funcs = data["funcs"]
    idx = data["targets"]
    starts_set = set(starts)
    rev = collections.defaultdict(list)
    for slot, tgt in ctx.rel.items():
        rev[tgt].append(slot)
    for a in addrs:
        req = int(a, 16)
        f = funcs.get(req)
        s = req
        if not f:
            owner, kind, sec = resolve_call_target(ctx, starts_set, req)
            if owner is None:
                print("\n%#x 不属于任何 Ghidra 起点（kind=%s, sec=%s）" % (req, kind, sec))
                continue
            s = owner
            f = funcs[s]
            print("\n%#x 不是 funcstart，归属 %#x（%s）" % (req, s, kind))
        d_sites = data.get("direct_call_sites", {}).get(s, ())
        d_fns = data.get("direct_caller_fns", {}).get(s, ())
        i_sites = data.get("indirect_call_sites", {}).get(s, ())
        i_fns = data.get("indirect_caller_fns", {}).get(s, ())
        leg_n = len(data.get("legacy_callers", {}).get(s, ()))
        leg_brk = data.get("legacy_clamped_breakdown", {}).get(s)
        slots = rev.get(s, ())
        print("\n=== %#x size=%#x size_fde=%#x insn=%d direct_callers=%d(fns=%d) "
              "indirect_callers=%d(fns=%d) legacy=%d slots=%d ==="
              % (s, f["size"], f["size_fde"], f["n_insn"],
                 len(d_sites), len(d_fns), len(i_sites), len(i_fns), leg_n, len(slots)))
        if leg_brk:
            print("  legacy_clamped=%s" % dict(leg_brk))
        if i_sites:
            print("  indirect_sites=%s"
                  % ", ".join("%#x@%#x[slot %#x %s]" % x for x in i_sites[:8]))
        locs = []
        strs = []
        for t in f["rips"]:
            k = idx.get(t)
            if not k:
                continue
            if k[0] == "loc" or k[0].startswith("loc:"):
                L = any_location(ctx, t)
                locs.append((k[0], "%s:%d:%d" % L if L else k[1]))
            elif k[0] == "str":
                strs.append(k[1])
        for fam, L in locs[:6]:
            print("  LOC[%s] %s" % (fam, L))
        for x in strs[:10]:
            print("  STR  %s" % x[:110])
        print("  self_calls=%d strides=%s ucomisd=%d jp=%d bulk=%d cmov=%d atomics=%d borrow=%d"
              % (f["self_calls"], ",".join("%#x" % v for v in f["strides"][:3]),
                 f["ucomisd"], f["jp"], f["bulk"], f["cmov"], len(f["atomics"]), len(f["borrow"])))
        print("  callees=%s" % ",".join("%#x" % c for c in f["callees"][:8]))


def cmd_sample(args):
    """**预注册抽样 + 人工复核清单**（种子写死，可复算）。"""
    import random as _r
    _r.seed(args.seed)
    rows = [r for r in read_tsv(OUT) if r["addr"].startswith("0x")]
    ctx, starts, data, _rows = build_all(verbose=False)
    funcs = data["funcs"]
    idx = data["targets"]
    by = collections.defaultdict(list)
    for r in rows:
        by[r["cls"]].append(r)
    PLAN = [(CLS_REAL, 0.10), (CLS_STD, 0.02), (CLS_GDX, 0.02),
            (CLS_OTHER, 0.02), (CLS_UNK, 0.01)]
    picked = []
    print("=== 预注册抽样（seed=%d）===" % args.seed)
    for cls, frac in PLAN:
        pool = sorted(by.get(cls, []), key=lambda r: r["addr"])
        k = max(1, int(round(len(pool) * frac)))
        sel = sorted(_r.sample(pool, min(k, len(pool))), key=lambda r: r["addr"])
        print("  %-14s 池 %5d × %4.1f%% ⇒ 抽 %3d" % (cls, len(pool), frac * 100, len(sel)))
        for r in sel:
            picked.append((cls, r, len(pool), k))
    with open(OUT_SAMPLE, "w", encoding="utf-8") as fh:
        fh.write("# global_triage_sampling.tsv —— **预注册抽样复核**（tools/global_triage.py --sample 生成）\n")
        fh.write("# 抽样率：real-missing 10%%；na:std-mono / na:gdext-glue / na:other 各 2%%；unknown 1%%\n")
        fh.write("#            （计划书 fixtures/global_triage_plan.txt 写的是 na 与 unknown 各 5%%；\n")
        fh.write("#             5%% 合计约 690 条不可能逐条人看 ⇒ **入库取样率下调并在此写明**，误差按实抽样本算）\n")
        fh.write("# seed=%d；verdict 由人工逐条读 dis/串/Location 后填写（agree / disagree / unclear）\n" % args.seed)
        fh.write("cls\taddr\tsub\tlayer\tsize\tmodule\tsample_n\tpool_n\tverdict\tnote\n")
        for cls, r, pool_n, k in picked:
            fh.write("\t".join([cls, r["addr"], r["sub"], r["layer"], r["size"], r["module"],
                                str(k), str(pool_n), "", ""]) + "\n")
    print("\n写出 %s（%d 条）" % (OUT_SAMPLE, len(picked)))
    # 人工复核清单（不提交，只给本轮读）
    dump = os.path.join(WORK, "review_dump.txt")
    with open(dump, "w", encoding="utf-8") as fh:
        for cls, r, pool_n, k in picked:
            a = int(r["addr"], 16)
            f = funcs.get(a)
            if not f:
                continue
            locs, strs = [], []
            for t in f["rips"]:
                kk = idx.get(t)
                if not kk:
                    continue
                if kk[0] == "loc":
                    L = any_location(ctx, t)
                    if L:
                        locs.append(L[0].split("/")[-1] + ":" + str(L[1]))
                elif kk[0] == "str":
                    strs.append(kk[1])
            nb = set(data["callers"].get(a, ()))
            clsof = {}
            for rr in read_tsv(OUT):
                if rr["addr"].startswith("0x"):
                    clsof[int(rr["addr"], 16)] = rr
            nbl = []
            for x in list(nb)[:6]:
                rr = clsof.get(x)
                if rr:
                    nm = rr["name"] or ""
                    nbl.append("%s(%s%s)" % ("%#x" % x, rr["cls"],
                                             (":" + nm.split("::")[-1][:18]) if nm else ""))
            nbc = collections.Counter(clsof[x]["cls"] for x in nb if x in clsof)
            d_sites = data["callers"].get(a, ())
            i_sites = data.get("indirect_call_sites", {}).get(a, ())
            fh.write("\n[%s] %s size=%s layer=%s sub=%s module=%s callers=%d(fns=%d) indirect=%d slots=%d\n"
                     % (cls, r["addr"], r["size"], r["layer"], r["sub"], r["module"],
                        len(d_sites), len(nb), len(i_sites), len(f["slots"])))
            fh.write("   locs: %s\n" % ("; ".join(locs[:3]) or "—"))
            fh.write("   strs: %s\n" % (" | ".join(x[:60] for x in strs[:4]) or "—"))
            fh.write("   feat: self=%d strides=%s cmp=%d/%d bulk=%d cmov=%d atomics=%d borrow=%d\n"
                     % (f["self_calls"], ",".join("%#x" % v for v in f["strides"][:2]),
                        f["ucomisd"], f["jp"], f["bulk"], f["cmov"],
                        len(f["atomics"]), len(f["borrow"])))
            fh.write("   nbr: %s | 邻居类分布 %s\n"
                     % ("; ".join(nbl) or "—", dict(nbc.most_common(4))))
    print("复核清单（不提交）：%s" % dump)




# ---------------------------------------------------------------------------
# 自校验沿用 T96 的三项对照并核准完整台账和入口。只读 fixtures。
# ---------------------------------------------------------------------------
def _expected_modules():
    """独立重算模块表（只用 read_boundary/read_cov/f3 标签 + Android 普查表，**不经过 classify**）。"""
    bnd = read_boundary()
    cov = {int(r["addr"], 16): r for r in read_cov()}
    lin, f12 = collections.Counter(), collections.Counter()
    for a, r in cov.items():
        mod = os.path.basename(bnd.get(a, {}).get("loc_main_file") or "")
        if mod:
            lin[mod] += 1
            if r["bucket"] in ("F1", "F2"):
                f12[mod] += 1
    f3, f3real = collections.Counter(), collections.Counter()
    for a, row in cov.items():
        if row["bucket"] == "F3":
            mod = row["module"]
            f3[mod] += 1
            if row["na_category"] == CLS_REAL:
                f3real[mod] += 1
    mods = {}
    if os.path.exists(CENSUS_TSV):
        with open(CENSUS_TSV, encoding="utf-8") as fh:
            for ln in fh:
                if ln.startswith("game_module\t"):
                    _, k, v = ln.rstrip("\n").split("\t")
                    mods[k] = int(v)
    noloc = collections.defaultdict(set)
    for r in read_tsv(DENOM_TSV):
        if r["form"] == "business" and r["verdict"].endswith("/denom:no-loc"):
            noloc[r["module"] + ".rs"].add(r["src_fn_group"])
    allmods = sorted(set(k + ".rs" if not k.endswith(".rs") else k for k in mods) | set(lin) | set(f3))
    rows = []
    for m in allmods:
        key = m[:-3] if m.endswith(".rs") else m
        rows.append((m, mods.get(key, 0), lin.get(m, 0), f12.get(m, 0),
                     f3.get(m, 0), f3real.get(m, 0), mods.get(key, 0) - f12.get(m, 0), len(noloc[m])))
    rows.sort(key=lambda r: (-r[1], -r[2]))
    return rows


def _read_modules_tsv(path):
    out = {}
    for row in read_tsv(path, False):
        mod = row["module"]
        if mod in out:
            raise ValueError("模块重复 %s" % mod)
        out[mod] = tuple(int(row[key]) for key in (
            "android_fns", "lin527", "lin_F1F2", "lin_F3", "lin_F3_real", "gap_proxy", "lin_fns_noloc"))
    return out


def checked_rows(path, starts, allow_legacy=False):
    """不能先转成 dict 再数行，否则重复地址会被覆盖。"""
    out = {}
    with open(path, encoding="utf-8") as src:
        lines = (line.rstrip("\n").split("\t") for line in src
                 if line.strip() and not line.startswith("#"))
        hdr = next(lines, None)
        if hdr == GLOBAL_COLS:
            cols = GLOBAL_COLS
        elif allow_legacy and hdr == LEGACY_GLOBAL_COLS:
            cols = LEGACY_GLOBAL_COLS
        else:
            raise ValueError("%s 表头不符" % path)
        for fields in lines:
            a = int(fields[0], 16)
            if len(fields) != len(cols) or a in out or fields[0] != "%#x" % a:
                raise ValueError("%s 列数、地址格式或重复地址 %s" % (path, fields[0]))
            out[a] = dict(zip(cols, fields))
    if list(out) != list(starts):
        raise ValueError("%s 起点缺失、多余或行序不符，读到 %d 条" % (path, len(out)))
    return out


def check_control(rows, baseline, allowed):
    """完整比较每一列。控制输出中恰好只有登记过的行可变动。"""
    if rows.keys() != baseline.keys():
        raise ValueError("控制输出与默认表的地址集合不同")
    changed = {a for a, r in rows.items() if r != baseline[a]}
    if changed != set(allowed):
        raise ValueError("差集不符，多 %s，少 %s" % (
            [hex(a) for a in sorted(changed - set(allowed))[:5]],
            [hex(a) for a in sorted(set(allowed) - changed)[:5]]))


def check_hard(rows, cov, bnd):
    if len(cov) != 527 or set(cov) != set(bnd) or set(cov) != {
            a for a, r in rows.items() if r["attributed"] == "hard"}:
        raise ValueError("527 归属地址集合不符")
    for a, c in cov.items():
        out = rows[a]
        cls, sub = ledger_label(c)
        layer = "L1-location" if c["bucket"] in ("F1", "F2") else "L1-ledger"
        if (out["name"] != c["name"] or out["module"] != bnd[a]["loc_main_file"]
                or os.path.basename(out["module"]) != c["module"]
                or (out["cls"], out["sub"], out["layer"]) != (cls, sub, layer)):
            raise ValueError("%#x 527 名称、模块、档位或排除类别不符" % a)


def check_representatives(rows):
    """从已落盘的类别反查每个代表，独立于构造 L6 行的代码。"""
    for record in read_tsv(ENTRIES, False):
        s, e = (int(record[k], 16) for k in ("linux", "end"))
        inside = {a: r for a, r in rows.items() if s <= a < e}
        reps = [a for a, r in inside.items() if r["cls"] == CLS_IMPL]
        hard = [a for a, r in inside.items() if r["sub"] in ("F1", "F2")]
        if reps != (hard or [s]) or len(reps) != 1:
            raise ValueError("%#x 区间内代表地址应唯一，实为 %s" % (s, [hex(a) for a in reps]))
        for addr, row in inside.items():
            if addr == reps[0]:
                continue
            expected = "dup:represented" if addr == s else "dup:ghidra-split"
            if (row["cls"], row["sub"]) != (CLS_OTHER, expected):
                raise ValueError("%#x 分段重复标识不符" % addr)


def cmd_self_check(argv):
    """只读。两份控制可由调用者提供，省略时从 L1–L5 重算并在内存中扣除对应层。"""
    try:
        mods = _expected_modules()
        if list(_read_modules_tsv(MODULES_TSV).items()) != [(r[0], r[1:]) for r in mods]:
            raise ValueError("模块、行序或字段与当前台账不符，请重算 --android-census")
        print("S1 模块 %d，Android %d，Linux %d，F1/F2 %d，F3 %d，无 Location 源码组 %d"
              % (len(mods), *(sum(r[i] for r in mods) for i in (1, 2, 3, 4, 7))))
        ctx, starts, _, initial = build_all(verbose=False, use_manual=False, use_entries=False)
        if len(starts) != 13263:
            raise ValueError("Ghidra 起点分母变化")
        actual = checked_rows(argv.out or OUT, starts)
        cov = {int(r["addr"], 16): r for r in read_cov()}
        check_hard(actual, cov, read_boundary())
        print("S2 全部 527 条名称、模块与档位一致", dict(collections.Counter(r["bucket"] for r in cov.values())))
        changes = observed_entries(ctx, starts, cov)
        no_manual = [dict(r, **changes.get(int(r["addr"], 16), {})) for r in initial]
        no_entries = [dict(r) for r in initial]
        apply_manual(no_entries, verbose=False)
        expected = [dict(r) for r in no_manual]
        apply_manual(expected, verbose=False)
        for r in expected:
            a = int(r["addr"], 16)
            if actual[a] != {k: str(v) for k, v in r.items()}:
                raise ValueError("%#x 与同源重算结果不符" % a)
        for name, path, control, allowed in (
                ("S3 T93", argv.baseline, no_manual, T93_MANUAL_NA),
                ("S4 入口", argv.entries_baseline, no_entries, changes)):
            baseline = {int(r["addr"], 16): {k: str(v) for k, v in r.items()} for r in control}
            if path and checked_rows(path, starts) != baseline:
                raise ValueError("%s 控制文件与重算结果不符" % name)
            check_control(actual, baseline, allowed)
            print("%s 差集恰好 %d 行（%s）" % (name, len(allowed), "已核文件" if path else "内存对照"))
        check_representatives(actual)
        print("各区间均只有一个实现代表，增列", dict(collections.Counter(r["sub"] for r in changes.values())))
    except (KeyError, ValueError, OSError) as exc:
        print("自检失败：%s" % exc)
        return 1
    print("自检通过")
    return 0


def cmd_write_diff(old_path, path=None):
    """写 `fixtures/global_triage_refresh_diff.tsv`：逐行改判台账（哪一行、原值、新值、依据）。"""
    if not os.path.exists(old_path):
        raise SystemExit("找不到旧快照：%s" % old_path)
    starts = build_index(verbose=False)[1]
    old = checked_rows(old_path, starts, allow_legacy=True)
    new = checked_rows(OUT, starts)
    cov = {int(r["addr"], 16): r for r in read_cov()}
    out = []
    kinds = collections.Counter()

    def add(kind, a, cause, ev):
        kinds[kind] += 1
        o, n = old.get(a), new.get(a)
        out.append(dict(kind=kind, addr="%#x" % a,
                        old_name=(o or {}).get("name") or "—",
                        name=(n or {}).get("name") or (o or {}).get("name") or "—",
                        module=(n or {}).get("module") or "—",
                        old_cls=(o or {}).get("cls") or "(不在旧快照)",
                        old_sub=(o or {}).get("sub") or "—",
                        old_layer=(o or {}).get("layer") or "—",
                        new_cls=(n or {}).get("cls") or "(不在新表)",
                        new_sub=(n or {}).get("sub") or "—",
                        new_layer=(n or {}).get("layer") or "—",
                        cause=cause, evidence=ev))

    for a in sorted(set(old) | set(new)):
        o, n = old.get(a), new.get(a)
        if o is not None and n is not None:
            common = [c for c in GLOBAL_COLS if c in o and c in n]
            if all(o[c] == n[c] for c in common):
                continue
        if n["layer"] == "L6-once":
            add("vtable-shim", a, n["evid"], "fixtures/button_callbacks.tsv")
        elif n["layer"] == "L6-level-once":
            add("vtable-shim", a, n["evid"], "fixtures/level_shims.tsv")
        elif n["layer"] == "L6-subscriber":
            add("callback", a, n["evid"], "fixtures/subscriber_slots.tsv")
        elif n["layer"] == "L6-manager":
            add(n["sub"], a, n["evid"], "fixtures/manager_callbacks.tsv")
        elif n["layer"] == "L6-weak":
            add(n["sub"], a, n["evid"], "fixtures/weak_callbacks.tsv")
        elif n["layer"] == "L6-cyclic":
            add("std-mono", a, n["evid"], "fixtures/cyclic_sites.tsv")
        elif n["layer"] == "L6-retain":
            add("std-mono", a, n["evid"], "fixtures/retain_sites.tsv")
        elif n["layer"] == "L6-contact":
            add("std-mono", a, n["evid"], "fixtures/contact_sites.tsv")
        elif n["layer"] == "L6-panic":
            add(n["sub"], a, n["evid"], "tools/panic_hook_oracle.py")
        elif n["layer"] == "L6-parser":
            add("std-mono" if n["cls"] == CLS_STD else "drop-glue",
                a, n["evid"], "tools/macos_parser.py")
        elif n["layer"] == "L6-time":
            add("drop-glue", a, n["evid"], "tools/time_probe_drop_oracle.py")
        elif n["layer"] == "L6-mutation":
            add("std-mono" if n["cls"] == CLS_STD else "drop-glue", a, n["evid"], "tools/function_mutation.py")
        elif n["layer"] == "L6-media":
            add("std-mono" if n["cls"] == CLS_STD else "drop-glue",
                a, n["evid"], "tools/media_drop_sites.py")
        elif n["layer"] == "L6-socket":
            add("std-mono", a, n["evid"], "tools/server_table_sites.py")
        elif n["layer"] == "L6-grid":
            add("std-mono", a, n["evid"], "tools/path_grid_oracle.py")
        elif n["layer"] == "L6-ban":
            add("std-mono", a, n["evid"], "tools/ban_sites.py")
        elif n["layer"] == "L6-value":
            add("std-mono", a, n["evid"], "tools/value_sites.py")
        elif n["layer"] == "L6-turn":
            add("std-mono", a, n["evid"], "fixtures/turn_sites.tsv")
        elif n["layer"] == "L6-collect":
            source = {0x3bf230: "fixtures/owner_queries.tsv", line_collector.START: "tools/line_collector.py",
                      target_collectors.COLLECT: "tools/target_collectors.py",
                      turn_lists.COLLECT: "tools/turn_lists.py",
                      **dict.fromkeys(function_collectors.DIGESTS, "tools/function_collectors.py")}[a]
            add("std-mono", a, n["evid"], source)
        elif n["layer"] == "L6-replay":
            add("callback" if n["sub"] == "closure-in-fn" else "vtable-shim",
                a, n["evid"], "fixtures/replay_callback.tsv")
        elif n["layer"] == "L6-drawer":
            add("callback" if n["sub"] == "closure-in-fn" else "vtable-shim",
                a, n["evid"], "fixtures/drawer_callbacks.tsv")
        elif n["layer"] == "L6-codec":
            add(n["sub"], a, n["evid"], "fixtures/enum_codecs.jsonl")
        elif n["layer"] == "L6-startup":
            add("std-mono" if n["cls"] == CLS_STD else n["sub"],
                a, n["evid"], "tools/startup_sites.py")
        elif n["layer"] == "L6-diagnostic":
            add("std-mono" if n["cls"] == CLS_STD else n["sub"],
                a, n["evid"], "tools/diagnostic_sites.py")
        elif n["layer"] == "L6-rng":
            add("third-party", a, n["evid"], "tools/random_stream_oracle.py")
        elif n["layer"] == "L6-classdb":
            add("registration", a, n["evid"], "fixtures/classdb_bindings.tsv")
        elif n["layer"] == "L6-register":
            add("registration", a, n["evid"], "fixtures/room_entries.jsonl")
        elif n["layer"] == "L6-callback":
            add("callback", a, n["evid"], "fixtures/campaign_callbacks.tsv")
        elif n["layer"].startswith("L6-audit194-"):
            grp = n["layer"].split("-")[-1]
            tsv = dict((g, f) for g, f, _ in AUDIT194_GROUPS).get(grp, "audit194_g*.tsv")
            add(n["sub"], a, n["evid"], f"fixtures/{tsv}")
        elif n["layer"].startswith("L6-unknown-b-"):
            grp = n["layer"].split("-")[-1]
            tsv = dict((g, f) for g, f, _, _ in UNKNOWN_B_GROUPS).get(grp, "unknown_b_*.tsv")
            add(n["sub"], a, n["evid"], f"fixtures/{tsv}")
        elif n["layer"].startswith("L6-unknown-c-"):
            grp = n["layer"].split("-")[-1]
            tsv = dict((g, f) for g, f, _, _ in UNKNOWN_C_GROUPS).get(grp, "unknown_c_*.tsv")
            add(n["sub"], a, n["evid"], f"fixtures/{tsv}")
        elif n["layer"].startswith("L6-v2-"):
            v2_map = {
                "L6-v2-task-b": "v2_task_b_review.tsv",
                "L6-v2-c23": "v2_task_c23_parents.tsv",
                "L6-v2-d12": "v2_task_d12_calls.tsv",
                "L6-v2-d34": "v2_task_d34_calls_lea.tsv",
                "L6-v2-e13": "v2_task_e13_short.tsv",
                "L6-v2-e2": "v2_task_e2_short.tsv",
                "L6-v2-g13": "v2_task_g13_preclass.tsv",
                "L6-v2-g46": "v2_task_g46_preclass.tsv",
            }
            tsv = v2_map.get(n["layer"], "v2_task_*.tsv")
            add(n["sub"], a, n["evid"], f"fixtures/{tsv}")
        elif n["layer"].startswith(fde_review.PREFIX):
            add(n["sub"], a, n["evid"], "fixtures/" + fde_review.TSV)
        elif n["layer"].startswith("L6-review-"):
            add(n["sub"], a, n["evid"], "fixtures/entry_review.tsv")
        elif n["layer"].startswith("L6-m6-"):
            add(n["sub"], a, n["evid"], "fixtures/teamwork_followup.tsv")
        elif n["layer"].startswith("L6-v3-"):
            import global_triage_v3
            tsv = global_triage_v3.V3_LAYER_TSV_MAP.get(n["layer"], "v3_task_*.tsv")
            add(n["sub"], a, n["evid"], f"fixtures/{tsv}")
        elif n["layer"].startswith("L6-"):
            add("entry", a, n["evid"], "fixtures/global_triage_entries.tsv")
        elif a in T93_MANUAL_NA:
            add("manual-t93", a, T93_MANUAL_NA[a][1], "fixtures/gap_modcontainer.tsv")
        elif a in cov:
            if (o["cls"], o["sub"]) != (n["cls"], n["sub"]):
                kind = ("ledger-gain" if o["cls"] != CLS_IMPL and n["cls"] == CLS_IMPL
                        else "ledger-lost" if o["cls"] == CLS_IMPL and n["cls"] != CLS_IMPL
                        else "sub-refresh" if n["cls"] == CLS_IMPL else "ledger-label")
            else:
                kind = "name-refresh" if o["name"] != n["name"] else "metadata"
            add(kind, a, n["evid"], "fixtures/function_coverage.tsv + fixtures/na_ledger_full.tsv")
        else:
            add("cascade" if n["layer"] in ("L4-prop", "L5-region") else "metadata",
                a, n["evid"], "fixtures/global_triage.tsv")
    cols = ["kind", "addr", "old_name", "name", "module", "old_cls", "old_sub", "old_layer",
            "new_cls", "new_sub", "new_layer", "cause", "evidence"]
    path = path or os.path.join(ROOT, "fixtures", "global_triage_refresh_diff.tsv")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("# 全局分类逐行变化，由 tools/global_triage.py --write-diff OLD.tsv 生成。\n")
        fh.write("# 比较 %s 与 fixtures/global_triage.tsv，包含仅依据更新的行。\n" % os.path.basename(old_path))
        fh.write("# 计数：" + " / ".join("%s %d" % (k, v) for k, v in kinds.most_common()) + "\n")
        fh.write("\t".join(cols) + "\n")
        for r in sorted(out, key=lambda x: (x["kind"], int(x["addr"], 16))):
            fh.write("\t".join(str(r[c]) for c in cols) + "\n")
    print("\n写出 %s（%d 行）" % (path, len(out)))
    for k, v in kinds.most_common():
        print("  %-14s %5d" % (k, v))
    return 0


# ---------------------------------------------------------------------------
def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--build-index", action="store_true")
    p.add_argument("--control", action="store_true")
    p.add_argument("--stats", action="store_true")
    p.add_argument("--dump", nargs="+", metavar="VADDR")
    p.add_argument("--sample", action="store_true")
    p.add_argument("--android-census", action="store_true")
    p.add_argument("--denom-outside", dest="denom_outside", action="store_true",
                   help="T105：量化 Android 无项目行号的源码组 → fixtures/denom_outside.tsv"
                        "（预注册 fixtures/denom_outside_plan.txt；C0–C5 全过才写）")
    p.add_argument("--control-only", dest="control_only", action="store_true",
                   help="--denom-outside 只跑 C0–C5 正/负对照，不写文件")
    p.add_argument("--check-ledger", dest="check_ledger", action="store_true",
                   help="--denom-outside 的**只读**新鲜度闸：重算后与已入库 fixtures/denom_outside.tsv "
                        "逐行比，不一致 rc=2 并逐行点名（不写任何文件；幂等）。"
                        "接在 tools/merge_check.py 的四件套里（T137）")
    p.add_argument("--no-noloc", dest="no_noloc", action="store_true",
                   help="旧行为：--android-census 不写 lin_fns_noloc 列（输出与 T105 之前逐字节相同）")
    p.add_argument("--seed", type=int, default=20261127)
    p.add_argument("--no-write", action="store_true")
    p.add_argument("--no-entries", action="store_true", help="跳过直接调用和分段归并，生成 S4 对照")
    p.add_argument("--entries-baseline", metavar="PATH", help="S4 对照文件（--no-entries --out 的产物）")
    p.add_argument("--no-manual", action="store_true",
                   help="不应用人工裁决表：全局分类不应用 T93_MANUAL_NA（复现\"未人工改判\"的"
                        "基线，自校验 S3 用）；--denom-outside 不应用 T107_MANUAL_NA/T110_MANUAL_IMPL"
                        "（T110；复现无 MANUAL 的算式，见 fixtures/denom_outside_refresh_plan.txt §4.3）")
    p.add_argument("--out", metavar="PATH", help="TSV 写到别处（默认 fixtures/global_triage.tsv）")
    p.add_argument("--self-check", action="store_true",
                   help="自校验 S1/S2/S3/S4（只读，不写 fixtures）；可配 --baseline <--no-manual 的输出>")
    p.add_argument("--check-entries", action="store_true",
                   help="只读核对 fixtures/global_triage_entries.tsv 与全部 L6 入口（不写文件）")
    p.add_argument("--baseline", metavar="PATH", help="--self-check 的基线（--no-manual --out 的产物）")
    p.add_argument("--write-diff", metavar="OLD_TSV",
                   help="写 fixtures/global_triage_refresh_diff.tsv（逐行改判台账），OLD_TSV = 旧快照")
    a = p.parse_args(argv)
    if a.build_index:
        build_index()
        return 0
    if a.control:
        return cmd_control(a)
    if a.dump:
        cmd_dump(a.dump)
        return 0
    if a.sample:
        cmd_sample(a)
        return 0
    if a.denom_outside:
        if a.check_ledger:
            return cmd_denom_check_ledger(a)
        return cmd_denom_outside(a)
    if a.android_census:
        return cmd_android_census(a)
    if a.self_check:
        return cmd_self_check(a)
    if a.check_entries:
        ctx, starts, _ = build_index(verbose=False)
        cov = {int(r["addr"], 16): r for r in read_cov()}
        changes = observed_entries(ctx, starts, cov)
        rows = read_tsv(ENTRIES, False)
        linux_only_n = sum(1 for r in rows if r["android"] == "—")
        print("entries OK: %d rows (%d android-paired + %d linux-only), L6 overrides: %d"
              % (len(rows), len(rows) - linux_only_n, linux_only_n, len(changes)))
        return 0
    if a.write_diff:
        return cmd_write_diff(a.write_diff, a.out)
    ctx, starts, data, rows = build_all(verbose=True, use_manual=not a.no_manual, use_entries=not a.no_entries)
    stats(rows)
    if not a.no_write and not a.stats:
        path = write_tsv(rows, a.out or OUT)
        print("\n写出 %s（%d 行；人工裁决表 %s）"
              % (path, len(rows), "关(--no-manual)" if a.no_manual else "开"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

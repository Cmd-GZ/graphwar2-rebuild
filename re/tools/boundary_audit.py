#!/usr/bin/env python3
"""「原版函数 → 真实源文件」的**逐函数**审计：527 个可归属函数 vs 我们的文件布局。

以 `panic::Location` 和 Ghidra 起点归属为索引，连接模块矩阵的文件映射。
输出 `re/fixtures/boundary_audit.tsv`。此表不裁决具体方法身份、内联调用者或行为等价。

* `match` 单模块且映射含同名文件。`clean` 表示仅一份，`split-N` 对应历史多文件布局。
* `mismatch` 单模块但映射没有同名文件，需人工复核。
* `multi` 锚点跨文件，登记各处依据，不能凭多数票移动实现。

## 两个必须说清的口径

1. **函数边界用 Ghidra 的 13,263 个 funcstarts**（`analysis/funcstarts_ghidra_va.pkl`），
   和 `re/tools/coverage_matrix.py` **同口径**，所以总数必须都是 **527 / 86**。
   ⚠️ 但 `.eh_frame` 的 FDE 和 Ghidra 边界**不是一回事**：求值器 `0x4eb9d0` 的 FDE 是
   `0x4eb9d0..0x4ebbe0`，而 Ghidra 在这段里切出了 `0x4eb9d0 / 0x4ebb01 / 0x4ebb59 / 0x4ebb68`
   四个入口；`0x4ebbce` 那条 `lea`（→ `math_function.rs:184:24`）按 Ghidra 边界归 **`0x4ebb68`**，
   不归 `0x4eb9d0`。⇒ `addr_probe.py locs 0x4eb9d0`（FDE 口径）会报 `math_function.rs`，
   而本脚本（Ghidra 口径）里 `0x4eb9d0` **不在** 527 里 —— 两个都对，别当成矛盾。
2. **按函数起点分别解码**。Ghidra 分段（`[funcstart_i, funcstart_{i+1})`）可能切开指令。
   报告没解完的区间数和剩余字节，再与 `coverage_matrix` 连续扫描 `.text` 的结果逐槽、逐指令
   对照。相同引用按同一组 Ghidra 起点归属。两种扫描一致不能证明起点本身都是源码函数边界。

## 名字从哪来

* `re/fixtures/name_to_addr_v2.tsv` —— **三向符号匹配**（Windows COFF + Android arm64 `.symtab`
  × 本 Linux 二进制，落地键是 `(file,line,col)` 双向唯一）。以匹配到的外层名作候选，`name_src=v2*`。
  同址多名（大函数把小函数内联掉，小函数的名字仍然合法地指向同一个地址）已由
  `three_way_match.py::assign_roles` 裁决：**一个地址只有一条 `role=outer` 行**当身份，
  其余降为 `inline-alias` 写在该行的 `inline_alias` 列（判据与正对照见 `re/docs/06-verification.md` (6-137)）。
  本脚本**只认 outer**；同一地址出现两条 outer 直接 `SystemExit`。
* `re/fixtures/hybrid_names.tsv` —— 结构指纹/顺序轴**预测**的候选名，`name_src=hyb:*`
  （高置信/推断/歧义/未知 四档）。候选名可用于阅读定位，**不能当结论**。
* 都没有 ⇒ `name_src=—`。

## 名字与 Location 的交叉核对

名字里的模块路径（`graphwar_xxx::Type::method`）来自**符号表**，`loc_main_file` 来自
**`panic::Location`**。两者不符时在 `basis` 里标 `名字模块≠主文件`，只能作跨文件线索。
当前 `0x4500c0` 的外层身份是 `graphwar_game_server::game_server_thread`，旧有的
`graphwar_server_connection_handler::new` 留在同址别名列，见 §137。

## 用法

    .reference/venv/bin/python re/tools/boundary_audit.py            # 生成 + 打印总账
    .reference/venv/bin/python re/tools/boundary_audit.py --check    # 只校验已入库台账是否还一致
    .reference/venv/bin/python re/tools/boundary_audit.py --control  # 只跑正对照（锚点自检）

产物：`re/fixtures/boundary_audit.tsv`（527 行，唯一真源；本脚本生成，不要手改）。
需要 `.reference/upstream/` 里的 `.so` 与 funcstarts pkl（都不入库，见 README）。
"""

import collections
import hashlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(ROOT)                 # gw2-rebuild/
sys.path.insert(0, HERE)

# ---------------------------------------------------------------------------
# 依赖 `re/tools/coverage_matrix.py` 做三件事：找二进制/pkl、解析 Location、
# 读取它的模块记录（module -> ours_file）。**不复制那套数据**，
# 否则两份模块表会漂。
# ---------------------------------------------------------------------------
import coverage_matrix as CM  # noqa: E402

from capstone import Cs, CS_ARCH_X86, CS_MODE_64               # noqa: E402
from capstone.x86 import X86_OP_MEM, X86_OP_IMM, X86_REG_RIP    # noqa: E402

TSV_PATH = os.path.join(ROOT, "fixtures", "boundary_audit.tsv")
TOOL_VERSION = "1"

# 正对照：解析器必须落 math_function.rs（`AGENTS.md`「间接调用与函数归属」第 2 条）
CONTROL_MUST_LAND = [(0x4ED670, "math_function.rs")]

# 已知的、必须能复现的三条 LevelRules 证据（`docs/02` §17.4 / `re/docs/06-verification.md` (6-59.2)）
LEVELRULES_ANCHORS = [
    (0x473520, "graphwar_game_state_manager.rs", 5,  "get_alive_teams"),
    (0x4759F0, "graphwar_game_state_manager.rs", 12, "queue_end_turn_trigger::{{closure}}"),
    (0x4780C0, "graphwar_game_state_manager.rs", 5,  "set_state"),
]

EXPECT_ATTRIBUTED = 527
EXPECT_CONTESTED = 86


# ---------------------------------------------------------------------------
# 名字表
# ---------------------------------------------------------------------------
def read_tsv(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            rows.append(line.rstrip("\n").split("\t"))
    return rows


def name_rows(filename, required):
    """Read the current name tables only. An older schema cannot identify outer rows."""
    path = os.path.join(ROOT, "fixtures", filename)
    require(os.path.isfile(path), f"boundary_audit: missing {filename}")
    rows = read_tsv(path)
    require(len(rows) > 1, f"boundary_audit: empty {filename}")
    header = rows[0]
    require(len(set(header)) == len(header) and set(required) <= set(header),
            f"boundary_audit: missing or duplicated columns in {filename}")
    for number, row in enumerate(rows[1:], 1):
        require(len(row) == len(header), f"boundary_audit: wrong width in {filename} row {number}")
        yield dict(zip(header, row))


def name_address(value):
    require(re.fullmatch(r"0x[0-9a-fA-F]+", value), f"boundary_audit: invalid address {value!r}")
    return int(value, 16)


def hybrid_tier(row):
    """The mode and confidence are a pair in hybrid_names, including for absent names."""
    mode, conf = row["mode"], row["confidence"]
    if mode == "none":
        require(not conf and not row["name"], "boundary_audit: unexpected name or confidence in none row")
        return None
    require(row["name"], "boundary_audit: missing hybrid name")
    if mode == "order" and conf == "order_tier=A":
        return "顺序A"
    if mode == "fp":
        match = re.fullmatch(r"fp:(高置信同源|推断同源|歧义|未知):score=-?[0-9]+\.[0-9]{4}:margin=-?[0-9]+\.[0-9]{4}", conf)
        if match:
            return match[1].removesuffix("同源")
    raise SystemExit(f"boundary_audit: unknown hybrid classification {mode!r} {conf!r}")


def load_names(funcstarts):
    """Only a resolved outer row identifies a function. Inline aliases are annotations.

    See §137 for the shared game_server_thread and setup_level addresses.
    A hybrid candidate never displaces the outer name.
    """
    names = {}
    aliases = {}
    sources = {"唯一锚": "v2唯一锚", "跨版本锚": "v2跨版本"}
    required = ("module", "type", "method", "x86_addr", "join_kind", "role", "inline_alias")
    for row in name_rows("name_to_addr_v2.tsv", required):
        join = row["join_kind"]
        if join in ("歧义", "未知"):
            require(row["role"] == "—" and not row["x86_addr"] and not row["inline_alias"],
                    "boundary_audit: unresolved v2 row carries an identity")
            continue
        require(join in sources and row["role"] == "outer" and row["module"] and row["method"],
                f"boundary_audit: invalid v2 identity {join!r} / {row['role']!r}")
        addr = name_address(row["x86_addr"])
        require(addr not in names, f"boundary_audit: multiple outer rows for {addr:#x}")
        module = row["module"].removesuffix(".rs") + ".rs"
        name = "::".join(x for x in (module, row["type"], row["method"]) if x)
        names[addr] = (name, sources[join])
        if row["inline_alias"]:
            aliases[addr] = row["inline_alias"].split("; ")

    seen = set()
    for row in name_rows("hybrid_names.tsv", ("x86_addr", "mode", "name", "confidence")):
        addr = name_address(row["x86_addr"])
        require(addr not in seen, f"boundary_audit: duplicate hybrid address {addr:#x}")
        seen.add(addr)
        tier = hybrid_tier(row)
        if tier is not None and addr not in names:
            names[addr] = (row["name"], "hyb:" + tier)
    require(seen == set(funcstarts), "boundary_audit: hybrid addresses differ from the function starts")
    require(names.keys() <= seen, "boundary_audit: v2 address outside the function starts")
    return names, aliases


# ---------------------------------------------------------------------------
# 原版这一半：按 Ghidra 函数边界重新同步地扫 `.text`，收 Location 投票
# ---------------------------------------------------------------------------
def scan_votes(E, locs, funcstarts):
    """返回 {funcstart: {(module, line): 引用指令数}}。

    区间 = `[funcstart_i, funcstart_{i+1})`，逐函数重新起反汇编器 —— 见文件头口径 2。
    """
    text = E.sec(".text")
    base, size = text["addr"], text["size"]
    blob = E.data[text["offset"]:text["offset"] + size]
    end = base + size
    starts = [a for a in funcstarts if base <= a < end]

    require(starts and starts[0] == base and all(a < b for a, b in zip(starts, starts[1:])),
            "boundary_audit: .text starts must be unique and strictly increasing")
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    votes = {}
    refs = {}
    gaps = skipped = 0
    for i, st in enumerate(starts):
        hi = starts[i + 1] if i + 1 < len(starts) else end
        off = st - base
        decoded_end = st
        for ins in md.disasm(blob[off:off + (hi - st)], st):
            decoded_end = ins.address + ins.size
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    tgt = (ins.address + ins.size + op.mem.disp) & 0xFFFFFFFFFFFFFFFF
                elif op.type == X86_OP_IMM:
                    tgt = op.imm & 0xFFFFFFFFFFFFFFFF
                else:
                    continue
                hit = locs.get(tgt)
                if hit is None:
                    continue
                refs.setdefault(tgt, []).append(ins.address)
                module, line, _col = hit
                votes.setdefault(st, {}).setdefault((module, line), 0)
                votes[st][(module, line)] += 1
        if decoded_end != hi:
            gaps += 1
            skipped += hi - decoded_end

    # A Ghidra boundary can split an instruction. Compare sites, not just vote totals.
    linear = CM.sweep_references(E, locs)
    if refs != linear:
        slot = next(p for p in sorted(refs.keys() | linear.keys()) if refs.get(p) != linear.get(p))
        raise SystemExit(f"boundary_audit: different references to {slot:#x}, "
                         f"segmented={refs.get(slot, [])}, linear={linear.get(slot, [])}")
    print(f"Location references: {sum(map(len, refs.values()))} match, "
          f"segmented scan left {gaps} partial ranges / {skipped} bytes")
    return votes


def module_votes(func_votes):
    """{(module,line): n} -> {module: {line, ...}}（与 coverage_matrix 的「按行去重」同口径）。"""
    out = {}
    for (module, line) in func_votes:
        out.setdefault(module, set()).add(line)
    return out


def pick_main(bymod):
    """锚点行数最多者胜，并列取模块名字典序 —— 与 coverage_matrix.attribute 完全同规则。"""
    return min(bymod, key=lambda m: (-len(bymod[m]), m))


# ---------------------------------------------------------------------------
# 汇编文本：每行的判定
# ---------------------------------------------------------------------------
def build_rows(votes, names, aliases=None):
    rows = []
    for addr in sorted(votes):
        bymod = module_votes(votes[addr])
        main = pick_main(bymod)
        main_lines = sorted(bymod[main])
        total = sum(len(v) for v in bymod.values())
        others = [(m, len(v)) for m, v in bymod.items() if m != main]
        others.sort(key=lambda kv: (-kv[1], kv[0]))

        rec = CM.M.get(main)
        ours = list(rec["ours"]) if rec else []
        require(len(set(ours)) == len(ours), f"boundary_audit: duplicate module path for {main}")
        require(all(os.path.isfile(os.path.join(REPO_ROOT, p)) for p in ours),
                f"boundary_audit: missing module path for {main}")
        ours_file = "+".join(ours) if ours else "—"
        same_named = ("src/" + main) in ours

        if len(bymod) > 1:
            verdict = "multi"
            counts = "+".join(str(n) for n in [len(bymod[main])] + [n for _m, n in others])
            basis = "Location 跨 %d 个文件（主:次 锚点行数 = %s）⇒ 边界无证据，不搬" % (len(bymod), counts)
        elif same_named:
            verdict = "match"
            if len(ours) == 1:
                basis = "clean：该模块只对应 1 个我方文件"
            else:
                basis = "split-%d：该模块被我方拆进 %d 个文件（逐函数落点无证据）" % (len(ours), len(ours))
        else:
            verdict = "mismatch"
            basis = "无同名文件：原版模块 %s 的我方实现在 %s" % (main, ours_file)

        name, name_src = names.get(addr, ("", "—"))
        if name:
            nm_mod = name.split("::", 1)[0]
            if nm_mod.endswith(".rs") and nm_mod != main:
                basis += "；名字模块≠主文件(名字=%s)" % nm_mod
        al = (aliases or {}).get(addr) or []
        if al:
            # 同址多名已裁决（docs/06-verification.md (6-137)）：本行名字是 outer，其余是 inline-alias
            basis += "；同址裁决：降 %d 条内联别名(%s)" % (
                len(al), "; ".join(a.split("(")[0] for a in al))
        hit = 100.0 * len(bymod[main]) / total if total else 0.0
        rows.append(dict(
            addr="0x%06x" % addr,
            name=name or "—",
            name_src=name_src,
            loc_main_file="src/" + main,
            loc_main_lines=",".join(str(x) for x in main_lines),
            loc_main_anchors=len(bymod[main]),
            loc_other_files=";".join("src/%s(%d)" % (m, n) for m, n in others) or "—",
            ours_file=ours_file,
            ours_hit="%d%%" % round(hit),
            verdict=verdict,
            basis=basis,
        ))
    return rows


HEADER_COLS = ["addr", "name", "name_src", "loc_main_file", "loc_main_lines",
               "loc_main_anchors", "loc_other_files", "ours_file", "ours_hit",
               "verdict", "basis"]


def render(rows, meta, control):
    out = []
    out.append("# boundary_audit.tsv —— 由 re/tools/boundary_audit.py 生成，**不要手改**")
    out.append("# 重算：.reference/venv/bin/python re/tools/boundary_audit.py          只校验：--check          正对照：--control")
    out.append("# 一行 = 一个**可归属函数**（按 panic::Location 硬归属，Ghidra 13,263 个 funcstarts 口径）")
    out.append("# 判定仅描述文件映射，具体函数归属与行为须另核：")
    out.append("#   match    单模块，且我方布局有一份同名文件 src/<模块>（basis 里再分 clean / split-N）")
    out.append("#   mismatch 单模块，映射不含同名文件，须核对实际源码")
    out.append("#   multi    Location 锚点跨 ≥2 个原版模块文件 ⇒ **一律不搬**，只登记")
    out.append("# loc_main_file：锚点行数最多的模块（并列取字典序，与 coverage_matrix.attribute 同规则）")
    out.append("# loc_main_lines：主文件里被引用的行号（升序）—— 可当证据直接去 diff 原版行号")
    out.append("# loc_other_files：其余模块 + 各自锚点行数（multi 的来源）")
    out.append("# ours_file：coverage-matrix 给该模块的我方文件；ours_hit：主文件锚点占全部锚点的比例")
    out.append("# name_src：v2* = 三向符号匹配的真名；hyb:* = 结构指纹预测的候选名（不当结论）；— = 无名")
    out.append("# 正对照：%s" % control)
    out.append("# 总数：%d 行（match %d / mismatch %d / multi %d）；binary_sha256=%s；funcstarts_sha256=%s"
               % (meta["rows"], meta["match"], meta["mismatch"], meta["multi"],
                  meta["binary_sha256"], meta["funcstarts_sha256"]))
    out.append("\t".join(HEADER_COLS))
    for r in rows:
        out.append("\t".join(str(r[c]) for c in HEADER_COLS))
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# 生成 + 自校验
# ---------------------------------------------------------------------------
def require(condition, message):
    if not condition:
        raise SystemExit(message)


def build():
    if not os.path.exists(CM.SO):
        raise SystemExit("boundary_audit: 找不到原版二进制 %s（本仓库不入库，见 README）" % CM.SO)
    if not os.path.exists(CM.FUNCSTARTS):
        raise SystemExit("boundary_audit: 找不到 %s（由 analysis/build_index.py 生成）" % CM.FUNCSTARTS)

    E = CM.Elf(CM.SO)
    locs = CM.resolve_locations(E, CM.find_literals(E))
    funcstarts = CM.load_funcstarts(CM.FUNCSTARTS)
    votes = scan_votes(E, locs, funcstarts)
    names, aliases = load_names(funcstarts)
    rows = build_rows(votes, names, aliases)

    # ---- 自校验 1：总数与跨模块数与 coverage_matrix 一致（同口径的硬证据） ----
    require(len(rows) == EXPECT_ATTRIBUTED, "boundary_audit: 可归属函数 %d != %d（口径与 coverage_matrix 不一致）" % (len(rows), EXPECT_ATTRIBUTED))
    contested = sum(1 for r in rows if r["verdict"] == "multi")
    require(contested == EXPECT_CONTESTED, "boundary_audit: multi %d != %d（口径与 coverage_matrix 不一致）" % (contested, EXPECT_CONTESTED))

    # ---- 自校验 2：正对照（AGENTS.md 的取数链自检） ----
    per_func = {}
    for r in rows:
        per_func[int(r["addr"], 16)] = r["loc_main_file"]
    control_bits = []
    for addr, want in CONTROL_MUST_LAND:
        got = per_func.get(addr)
        require(got == "src/" + want, "boundary_audit 正对照失败：0x%x 落 %r，期望 src/%s" % (addr, got, want))
        control_bits.append("0x%x -> %s ✓" % (addr, want))
    # 求值器 0x4eb9d0：Ghidra 口径下**不在** 527 里（见文件头口径 1），这里显式钉住
    require(0x4EB9D0 not in per_func, "boundary_audit: 0x4eb9d0 出现在 527 里了 —— 文件头口径 1 的前提已变，需要复核")
    control_bits.append("0x4eb9d0 不在 527（Ghidra 切分，见文件头口径 1）✓")

    # ---- 自校验 3：LevelRules 三条证据必须复现（docs/02 §17.4 / docs/06-verification.md (6-59.2)） ----
    for addr, want, want_anchors, label in LEVELRULES_ANCHORS:
        got = per_func.get(addr)
        require(got == "src/" + want, "boundary_audit: LevelRules 证据 %s(0x%x) 落 %r，期望 src/%s" % (label, addr, got, want))
        row = next(r for r in rows if r["addr"] == "0x%06x" % addr)
        require(row["loc_main_anchors"] == want_anchors, "boundary_audit: %s(0x%x) 锚点数 %s != %d" % (
                label, addr, row["loc_main_anchors"], want_anchors))

    # ---- 自校验 4：同址多名已裁决（docs/06-verification.md (6-137)）----
    # `load_names()` 已经保证「一个地址只有一条 outer」；这里只报裁决规模，并把数字写进表头。
    n_alias_addr = len(aliases)
    n_alias = sum(len(v) for v in aliases.values())
    control_bits.append("同址多名裁决：%d 个地址 / 降 %d 条 inline-alias ✓" % (n_alias_addr, n_alias))

    meta = dict(
        rows=len(rows),
        match=sum(1 for r in rows if r["verdict"] == "match"),
        mismatch=sum(1 for r in rows if r["verdict"] == "mismatch"),
        multi=contested,
        binary_sha256=E.sha256,
        funcstarts_sha256=hashlib.sha256(open(CM.FUNCSTARTS, "rb").read()).hexdigest(),
    )
    control = "；".join(control_bits + ["LevelRules 0x473520/0x4759f0/0x4780c0 -> "
                                      "graphwar_game_state_manager.rs ✓"])
    return rows, meta, control, votes, locs, funcstarts


def summary(rows, meta):
    print()
    print("%d 个可归属函数：match %d / mismatch %d / multi %d"
          % (meta["rows"], meta["match"], meta["mismatch"], meta["multi"]))
    print("名字：同址多名已裁决（role=outer 唯一）——降为 inline-alias 的见各行的 basis")
    print()
    print("multi 的来源（主文件:次文件 锚点行数分布）：")
    dist = collections.Counter(r["loc_other_files"].count(";") + 1 for r in rows if r["verdict"] == "multi")
    print("  跨 %s 个文件" % " / ".join("%d:%d" % (k, dist[k]) for k in sorted(dist)))
    print()
    print("mismatch 清单：")
    bad = [r for r in rows if r["verdict"] == "mismatch"]
    for r in sorted(bad, key=lambda x: (x["loc_main_file"], x["addr"])):
        print("  %s  %-14s %-38s ours=%s" % (r["addr"], r["verdict"], r["loc_main_file"], r["ours_file"]))
    if not bad:
        print("  （无）")
    print()
    print("match 里被我方拆成多文件的模块（split-N，逐函数落点仍无证据）：")
    split = collections.Counter()
    for r in rows:
        if r["verdict"] == "match" and r["basis"].startswith("split"):
            split[(r["loc_main_file"], r["ours_file"])] += 1
    for (loc, ours), n in sorted(split.items(), key=lambda kv: (-kv[1], kv[0])):
        print("  %-42s %2d 个函数  ->  %s" % (loc, n, ours))
    if not split:
        print("  （无）")
    print()


# ---------------------------------------------------------------------------
# 补充轴：**我方文件自己点名的原版地址**归哪个模块（线索档，不是判据）
# ---------------------------------------------------------------------------
# 527 行台账判的是「原版函数的 Location vs 我们的文件布局」。它判不出下面这类事：
# 我方文件里**自己重写**了一段属于别的模块的行为（`LevelRules` 就是这种 ——
# 它没有对应的原版"函数"，所以不会出现在 527 行里）。可机器判的替代口径是：
# 我方文件在注释/断言里点名的原版地址，其 Location 主文件是不是本文件名。
# 这是**线索**（注释可能过期），但它正好把"哪些文件里混着别的模块的行为"排出来。
ADDR_RE = re.compile(r"0x([0-9a-f]{6,7})\b")


def citations(rows):
    """返回 [(我方文件, 引用数, 本文件命中, {别的模块: (引用数, {addr...})})]。"""
    per = {int(r["addr"], 16): r for r in rows}
    out = []
    for dirpath, _dirs, files in os.walk(os.path.join(REPO_ROOT, "src")):
        for fn in sorted(files):
            if not fn.endswith(".rs"):
                continue
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, REPO_ROOT)
            src = open(path, encoding="utf-8", errors="replace").read()
            cnt = collections.Counter()
            addrs = collections.defaultdict(set)
            for m in ADDR_RE.finditer(src):
                a = int(m.group(1), 16)
                rec = per.get(a)
                if rec is None:
                    continue
                cnt[rec["loc_main_file"]] += 1
                addrs[rec["loc_main_file"]].add(a)
            if not cnt:
                continue
            own = "src/" + fn
            other = {k: (cnt[k], addrs[k]) for k in cnt if k != own}
            out.append((rel, sum(cnt.values()), cnt.get(own, 0), other))
    out.sort(key=lambda r: (-sum(v[0] for v in r[3].values()), r[0]))
    return out


def print_citations(rows):
    print("我方文件点名的原版地址（按「点名了别的模块多少次」降序；线索档）")
    print("%-52s %5s %6s  %s" % ("我方文件", "引用", "本模块", "点名到的别的模块（次数）"))
    for rel, tot, own, other in citations(rows):
        if not other:
            continue
        top = ", ".join("%s×%d" % (k.replace("src/", ""), v[0])
                        for k, v in sorted(other.items(), key=lambda kv: (-kv[1][0], kv[0]))[:5])
        print("%-52s %5d %6d  %s" % (rel, tot, own, top))
    print()


# ---------------------------------------------------------------------------
# 「不是 FDE 起点」的已知集（2026-11-29 T119 报、lead 复核）
# ---------------------------------------------------------------------------
# 527 行里绝大多数地址都是 `.eh_frame` 的 FDE 起点（= 真函数入口）。实测**只有 4 条不是**，
# 全是 `math_function.rs` 的 v2 锚点落在函数体内（Ghidra 伪起点 / 锚点地址）：
#
#   0x4eb86a → FDE 0x4eb830..0x4eb920（remove_offset，+0x3a）
#   0x4eb94b → FDE 0x4eb920..0x4eb9cb（无名，+0x2b）
#   0x4ebb68 → FDE 0x4eb9d0..0x4ebbe0（**求值器 eval**，+0x198）
#   0x4eccb3 → FDE 0x4ec160..0x4ed66e（to_string_recursive，+0xb53）
#
# **不把地址改成 FDE 起点**：`boundary_audit.tsv` 的 addr 是 function_coverage / coverage_matrix /
# 所有多口径指标的键，改址会连带改全部历史读数；而"这 4 条锚在体内"本身不影响判档
# （它们的 `ours_file` 与 FDE 起点同属 `math_function.rs`）。
# ⇒ 用这条断言**防扩散**：将来若新锚点又落在体内，这里会报出来。
KNOWN_NON_FDE_STARTS = {
    0x4EB86A: 0x4EB830,
    0x4EB94B: 0x4EB920,
    0x4EBB68: 0x4EB9D0,
    0x4ECCB3: 0x4EC160,
}


def check_fde_starts(rows):
    """报 527 行里不是 FDE 起点的地址，并与已知集比对。返回错误信息（None = 通过）。"""
    try:
        from loc_xrefs import Elf, parse_eh_frame
        elf = Elf(CM.SO)   # coverage_matrix 已给出 .so 路径（.reference/upstream/libgraphwarrust.so）
        eh = elf.sec(".eh_frame")
        fdes = parse_eh_frame(elf.data[eh["offset"]:eh["offset"] + eh["size"]], eh["addr"])
    except Exception as exc:                                    # noqa: BLE001
        return "无法读取或解析 .eh_frame：%s" % exc
    starts = {s for s, _ in fdes}
    if len(starts) != 13430 or len(fdes) != len(starts):
        return f"FDE 数量不符或起点重复：{len(fdes)}/{len(starts)}"
    ordered = sorted(fdes)
    if (any(length <= 0 for _, length in ordered)
            or any(a + size > b for (a, size), (b, _) in zip(ordered, ordered[1:]))):
        return "FDE 区间非正或重叠"
    interior = {}
    for r in rows:
        a = int(r["addr"], 16)
        if a in starts:
            continue
        interior[a] = next((s for s, ln in fdes if s < a < s + ln), None)
    if interior != KNOWN_NON_FDE_STARTS:
        changed = interior.items() ^ KNOWN_NON_FDE_STARTS.items()
        keys = sorted({a for a, _ in changed})
        return "FDE 体内锚点或所属起点与已知集不一致：" + ", ".join(
            f"{a:#x}(host={hex(interior[a]) if interior.get(a) is not None else '—'})" for a in keys[:8]
        )
    return None


def main(argv):
    if len(argv) > 1 or (argv and argv[0] not in ("--check", "--control", "--citations")):
        raise SystemExit("usage: boundary_audit.py [--check | --control | --citations]")
    check = "--check" in argv
    control_only = "--control" in argv
    want_citations = "--citations" in argv

    rows, meta, control, votes, locs, funcstarts = build()
    if control_only:
        print("正对照：")
        print("  " + control.replace("；", "\n  "))
        return 0
    if want_citations:
        print_citations(rows)
        return 0

    fde_err = check_fde_starts(rows)
    if fde_err:
        print("boundary_audit: ✗ " + fde_err)
        return 1
    text = render(rows, meta, control)
    if check:
        if not os.path.exists(TSV_PATH):
            print("boundary_audit --check: 缺 %s（先跑一次不带 --check）"
                  % os.path.relpath(TSV_PATH, ROOT))
            return 1
        with open(TSV_PATH, encoding="utf-8") as fh:
            if fh.read() != text:
                print("boundary_audit --check: %s 与重算结果不一致（重跑一次生成）"
                      % os.path.relpath(TSV_PATH, ROOT))
                return 1
        print("boundary_audit --check: OK（FDE 起点检查：通过）")
        summary(rows, meta)
        return 0

    with open(TSV_PATH, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    print("wrote %s（%d 行）" % (os.path.relpath(TSV_PATH, ROOT), len(rows)))
    print("正对照：" + control)
    summary(rows, meta)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

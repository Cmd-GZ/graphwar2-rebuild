#!/usr/bin/env python3
"""Group references to Rust source literals by Ghidra .text start.

The two TSVs are overlapping lookup tables, not unique function ownership.
Count exact literal addresses and validated Location starts. A nearby string
is not evidence. Keep max_line for inline :line suffixes only.

Run .reference/venv/bin/python re/tools/module_map.py --check in the repo.
Inputs are the original Linux library and analysis/funcstarts_ghidra_va.pkl.
"""

import argparse
import bisect
import collections
import csv
import hashlib
import os
from pathlib import Path
import pickle
import re

from loc_xrefs import Elf

HERE = os.path.dirname(os.path.abspath(__file__))
SUB = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(SUB)


def _find_analysis_root():
    for env in ("EMU", "GW2_ROOT"):
        val = os.environ.get(env)
        if val and os.path.isfile(os.path.join(val, "analysis", "elf.py")):
            return val
    d = REPO_ROOT
    for _ in range(8):
        for cand in (
            os.path.join(d, ".reference", "upstream"),
            os.path.join(d, ".reference", "analysis-repo"),
            d,
        ):
            if os.path.isfile(os.path.join(cand, "analysis", "elf.py")):
                return cand
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return os.path.join(REPO_ROOT, ".reference", "analysis-repo")


ROOT = _find_analysis_root()


def find_funcstarts():
    env = os.environ.get("GW2_FUNCSTARTS")
    if env and os.path.isfile(env):
        return env
    rel = os.path.join("analysis", "funcstarts_ghidra_va.pkl")
    d = REPO_ROOT
    for _ in range(8):
        for cand in (
            os.path.join(d, ".reference", "upstream", rel),
            os.path.join(d, ".reference", "analysis-repo", rel),
            os.path.join(d, rel),
        ):
            if os.path.isfile(cand):
                return cand
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return os.path.join(ROOT, rel)


SO = next(
    (p for p in (
        os.path.join(ROOT, "libgraphwarrust.so"),
        os.path.join(REPO_ROOT, ".reference", "upstream", "libgraphwarrust.so"),
        os.path.join(REPO_ROOT, ".reference", "game", "libgraphwarrust.so"),
        os.path.join(REPO_ROOT, ".reference", "steam", "2026-08-28", "libgraphwarrust.so"),
    ) if os.path.exists(p)),
    os.path.join(ROOT, "libgraphwarrust.so"),
)
PATTERN = re.compile(rb"src/((?:graphwar_)?[a-z0-9_]+\.rs)(?::(\d+))?")


def section_of(secs, pos):
    """文件偏移 -> 虚拟地址；返回 (addr, section_name) 或 None。"""
    for name, s in secs.items():
        if s["offset"] <= pos < s["offset"] + s["size"]:
            return s["addr"] + (pos - s["offset"]), name
    return None


def text_refs(elf, targets):
    """Stream RIP-relative references. A matching integer operand is insufficient."""
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from capstone.x86 import X86_OP_MEM, X86_REG_RIP

    text = elf.sec(".text")
    code = memoryview(elf.data)[text["offset"]:text["offset"] + text["size"]]
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    refs = collections.defaultdict(list)
    pos = 0
    while pos < len(code):
        start = pos
        for ins in md.disasm(code[start:start + 65536], text["addr"] + start):
            pos += ins.size
            for op in ins.operands:
                if op.type != X86_OP_MEM or op.mem.base != X86_REG_RIP:
                    continue
                target = ins.address + ins.size + op.mem.disp
                if target in targets:
                    refs[target].append(ins.address)
        if start == pos:
            raise ValueError(f"incomplete instruction at {text['addr'] + pos:#x}")
    return refs


def collect(elf, starts):
    ro, dr = elf.sec(".rodata"), elf.sec(".data.rel.ro")
    literals = {}
    for match in PATTERN.finditer(elf.read(ro["addr"], ro["size"])):
        addr = ro["addr"] + match.start()
        literals[addr] = (match[1].decode(), int(match[2] or 0), len(match[0]))

    slots = {}
    for slot, addr in elf.relative_relocs().items():
        if addr not in literals or not dr["addr"] <= slot <= dr["addr"] + dr["size"] - 24:
            continue
        if (elf.u64(slot + 8) == literals[addr][2]
                and 0 < elf.u32(slot + 16) < 100000 and 0 < elf.u32(slot + 20) < 4096):
            slots[slot] = addr

    refs = text_refs(elf, literals.keys() | slots.keys())
    per_module = {}
    for target, pcs in refs.items():
        addr = slots.get(target, target)
        module, line, _ = literals[addr]
        rec = per_module.setdefault(module, {"funcs": set(), "refs": 0, "lines": set()})
        if line:
            rec["lines"].add(line)
        for pc in pcs:
            i = bisect.bisect_right(starts, pc) - 1
            if i < 0:
                raise ValueError(f"instruction before first function at {pc:#x}")
            rec["funcs"].add(starts[i])
            rec["refs"] += 1
    referenced = slots.keys() & refs.keys()
    print(f"{sum(len(refs[s]) for s in referenced)} references to {len(referenced)} Locations, "
          f"{sum(len(refs[s]) for s in literals.keys() & refs.keys())} direct references")
    return per_module


def render(per_module):
    rows = []
    for module, rec in per_module.items():
        funcs = sorted(rec["funcs"])
        rows.append((module, len(funcs), rec["refs"],
                     funcs[0] if funcs else 0,
                     funcs[-1] if funcs else 0,
                     max(rec["lines"]) if rec["lines"] else 0))
    rows.sort(key=lambda r: (-r[1], r[0]))

    funcs = ["module\tfunc_addr\n"]
    for module in sorted(per_module):
        if module.startswith("graphwar_"):
            for f in sorted(per_module[module]["funcs"]):
                funcs.append(f"{module}\t{f:#x}\n")
    summary = ["module\tfunctions\trefs\tfirst_func\tlast_func\tmax_line\n"]
    summary.extend("%s\t%d\t%d\t0x%x\t0x%x\t%d\n" % row for row in rows)
    return {"module_map.tsv": "".join(summary), "module_funcs.tsv": "".join(funcs)}


def check_starts(found, audit):
    lines = (line for line in audit.splitlines() if line and not line.startswith("#"))
    addresses = [int(row["addr"], 16) for row in csv.DictReader(lines, delimiter="\t")]
    if len(addresses) != len(found) or set(addresses) != found:
        raise ValueError("source-reference and boundary audit address sets disagree")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare both tables without writing")
    args = parser.parse_args()
    elf = Elf(SO)
    if hashlib.sha256(elf.data).hexdigest() != "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187":
        raise SystemExit("expected Linux 2.0.60")
    raw = Path(find_funcstarts()).read_bytes()
    if hashlib.sha256(raw).hexdigest() != "b9bba35bbca95ce1040109b0a711cf77d0ff2d678b7e0b5f7220db588df74c3a":
        raise SystemExit("unexpected funcstarts_ghidra_va.pkl")
    starts = sorted(pickle.loads(raw))
    per_module = collect(elf, starts)
    for name, text in render(per_module).items():
        path = Path(SUB) / "fixtures" / name
        if args.check:
            if path.read_bytes() != text.encode():
                raise SystemExit(f"stale {name}")
        else:
            path.write_bytes(text.encode())
    funcs = set().union(*(rec["funcs"] for rec in per_module.values()))
    if args.check:
        check_starts(funcs, (Path(SUB) / "fixtures/boundary_audit.tsv").read_text())
    print(f"{len(per_module)} source names, {len(funcs)}/{len(starts)} distinct .text starts")
    project = [rec["funcs"] for name, rec in per_module.items() if name.startswith("graphwar_")]
    print(f"{sum(len(rec['funcs']) for rec in per_module.values())} overlapping pairs, "
          f"graphwar_: {len(project)} files, {sum(map(len, project))} pairs, "
          f"{len(set().union(*project))} distinct starts")
    for module, rec in sorted(per_module.items(), key=lambda pair: (-len(pair[1]["funcs"]), pair[0]))[:25]:
        print(f"{module:46} {len(rec['funcs']):6} {rec['refs']:6} {max(rec['lines'], default=0):6}")


if __name__ == "__main__":
    main()

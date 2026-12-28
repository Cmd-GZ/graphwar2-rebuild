#!/usr/bin/env python3
"""Bind corrected Linux entry identities, instruction interiors and basic blocks to their evidence.

The observations are regenerated from the binaries, never from global_triage.tsv.
The lightweight projection can be checked without redistributing those binaries.
"""
import argparse
import csv
import hashlib
import io
import re
from collections import Counter
from pathlib import Path

FIX = Path(__file__).resolve().parents[1] / "fixtures"
TSV = "fde_review.tsv"
PREFIX = "L6-sites-"
SHA = "2030a9b6653363fea90a6779940ace5d00557452b3d27de15600f130cd6703cf"
SIZES = {"clap": 9, "godot": 13, "sort": 6, "runtime": 4, "interior": 14, "low": 130,
         "tls": 2, "state": 12, "drops": 5, "audio": 2, "fmt": 7, "high": 2, "channels": 6, "medium": 2, "replay": 3,
         "expected": 2}
FIELDS = ("addr group fde_start fde_end old_layer old_cls old_sub cls sub role probe evidence").split()
PROBES = dict(clap="clap_argument_sites", godot="godot_drop_sites", sort="std_fde_edges",
              runtime="std_fde_edges", interior="fde_interiors", low="low_fde_sites",
              tls="f2_tls", state="f2_state_tables", drops="f2_drop_names", audio="audio_drop_sites",
              fmt="f2_fmt", high="f2_high_edges", channels="f2_high_edges", medium="f2_medium",
              replay="replay_result_drop", expected="replay_expected")
# The values are the enclosing FDE bounds and one observed direct predecessor.
BLOCKS = {
    0x5E0C95: (0x5E0850, 0x5E0E05, 0x5E0BFD),
    0x780277: (0x780060, 0x7805D3, 0x7800B0),
    0x780562: (0x780060, 0x7805D3, 0x78044F),
    0x8A84A0: (0x8A8450, 0x8A8552, 0x8A84F0),
}
STD, GODOT, OTHER = "na:std-mono", "na:gdext-glue", "na:other"
SPLIT = "dup:ghidra-split"


def require(ok, why):
    if not ok:
        raise ValueError(why)


def v3_row(kind, cls, sub, name, label):
    key = "v3_task_e_" + ("clap_regex" if kind == "clap" else "ruststd")
    return dict(cls=cls, sub=sub, name=name, attributed="entry", module="—", layer="L6-v3-e-" + kind,
                evid=f"观测 {label}；见 fixtures/{key}.tsv 与 tools/{key}.py")


# These corrections supersede exact historical verdicts. Keep checking
# their original names and evidence against the independent frozen ledgers.
_DOWNCAST = v3_row("ruststd", OTHER, "clap-anstream",
                   "clap_builder::util::any_value::AnyValue::downcast::<T>", "R_CLAP_ANYVALUE_DOWNCAST")
# These are the superseded v3 roles, not the inferred channel types.
CHANNELS = {
    **dict.fromkeys((0x5293D0, 0x5934C0, 0x593880), "Sender"),
    **dict.fromkeys((0x529E90, 0x52A200, 0x52B450), "Receiver"),
}
PRIOR = {
    **{pc: v3_row("ruststd", OTHER, "tokio-sync",
                  f"<tokio::sync::oneshot::{role}<T> as core::ops::drop::Drop>::drop",
                  "R_TOKIO_ONESHOT_DROP") for pc, role in CHANNELS.items()},
    0x8340B0: dict(cls=OTHER, sub="third-party", attributed="entry", module="—", layer="L6-v3-c2",
                   name="<clap_builder::builder::command::Command>::_propagate / recursive subcommand clone helper",
                   evid="观测 >=0x800000；见 fixtures/v3_task_c2_reexposed.tsv 与 tools/v3_task_c2_reexposed.py"),
    0x8DBC80: v3_row("ruststd", GODOT, "gdext-init",
                     "godot_ffi::OnceLock::call_once_wrapper", "R_GDEXT_FFI_ONCELOCK"),
    0x3C9E20: v3_row("clap", STD, "drop-glue", "core::ptr::drop_in_place::<clap_builder::builder::arg::Arg>",
                    "std_drop_glue"),
    0x3EDF30: _DOWNCAST,
    0x3EE030: _DOWNCAST,
    0x8623F0: v3_row("clap", STD, "drop-glue",
                    "core::ptr::drop_in_place::<alloc::sync::Arc<dyn core::any::Any+Send+Sync>>", "std_drop_glue"),
}


def before(pc, group):
    if pc in PRIOR:
        return tuple(PRIOR[pc][k] for k in ("layer", "cls", "sub"))
    if group == "clap":
        if pc in (0x3C0D00, 0x437270, 0x4377B0):
            return "L1-location", STD, "std:"
        return "L3-str", GODOT, "str-godot"
    if group == "godot":
        return "L4-prop", GODOT, "prop:gdext"
    if group == "runtime":
        return "L2-struct", GODOT, "struct:G1"
    if pc in (0x3ED890, 0x3EDB00, 0x3EDCE0):
        return "L1-location", GODOT, "loc-gdext"
    if pc == 0x8BC9A0:
        return "L1-location", STD, "std:"
    if pc == 0x83E840:
        return "L2-struct", STD, "struct:sortmono"
    if pc == 0x480790:
        return "L3-str", GODOT, "str-godot"
    if pc == 0x396DE0:
        return "L3-str", OTHER, "derive:serde"
    if pc in (0x37BC10, 0x37D0F0, 0x830430, 0x837DD0):
        return "L4-prop", OTHER, "prop:third"
    if pc in (0x443780, 0x8A84A0, 0x8A84E5):
        return "L5-region", GODOT, "region:gdext"
    return "L5-region", OTHER, "region:third"


def generate():
    from importlib import import_module
    from addr_probe import Ctx, SO_DEFAULT, ghidra_starts
    import clap_argument_sites as clap
    import fde_interiors
    import godot_drop_sites as godot
    import low_fde_sites
    import std_fde_edges as std

    ctx = Ctx(SO_DEFAULT)
    starts = set(ghidra_starts() or [])
    records = {}

    def add(group, pc, cls, sub, role, note):
        require(pc in starts and pc not in records, f"unexpected or duplicate address {pc:#x}")
        lo, hi = ctx.fde_extent(pc)
        records[pc] = (hex(pc), group, hex(lo), hex(hi), *before(pc, group), cls, sub, role, PROBES[group], note)

    for pc, (cls, sub, role, note) in clap.entries(ctx).items():
        add("clap", pc, cls, sub, role, note)
    callers = godot.call_sites()
    for pc, desc in godot.validate(ctx, starts).items():
        sites = callers[pc]
        call = min(sites)
        detail = f"观测 {len(sites)} 个调用点，含 {sites[call]:#x}@{call:#x}。"
        if pc == 0x3C9D10:
            detail += "按参数数组及方法上下文定名，和 PropertyInfo 释放同形。"
        if pc == 0x502400:
            detail += "限于 PropertyInfo 族，未唯一确定类型。"
        add("godot", pc, *desc, detail)
    elf = std.LinuxElf(Path(ctx.so))
    std.incoming(elf)
    std.linux_sorts(elf)
    std.compare(elf, std.LIB)
    for pc, (role, state, width, _, slot, count, _) in std.G1.items():
        add("runtime", pc, STD, "spec-std", role,
            f"观测 槽 {slot:#x} 的 {count} 次调用，{width} B 原子操作指向 {state:#x}。")
    for q, slot, heap, split, ins, stride, _ in std.SORTS:
        ipn, jump = std.IPN_CALLS[q]
        note = f"观测 {ipn:#x}@{jump:#x} → {q:#x} → 槽 {slot:#x} → {heap:#x}，步长 {stride} B。"
        for pc, role in ((ipn, std.IPN), (q, std.QS)):
            add("sort", pc, STD, "slice-sort", f"{role} [stride {stride}]", note)
        require(heap not in starts, f"unexpected heapsort entry {heap:#x}")
        lo, hi = ctx.fde_extent(split)
        require(lo == heap, f"wrong sort parent {split:#x}")
        add("sort", split, STD, SPLIT, f"mid-insn({lo:#x}..{hi:#x}, +{split-ins}@{ins:#x})",
            note + "推断父函数为 heapsort。")
    for group, tool in (("interior", fde_interiors), ("low", low_fde_sites)):
        for pc, desc in tool.validate(ctx, starts).items():
            add(group, pc, *desc, "观测 从父 FDE 顺序解码，该字节位于指令内部。")
    for group in ("tls", "state", "drops", "audio", "fmt", "high", "medium", "replay", "expected"):
        tool = import_module(PROBES[group])
        for pc, desc in tool.validate(starts.copy()).items():
            # The channel drops and state helpers share one emulation run.
            add("channels" if group == "high" and pc in CHANNELS else group, pc, *desc)
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter="\t", lineterminator="\n")
    writer.writerow(FIELDS)
    writer.writerows(records[a] for a in sorted(records))
    return buf.getvalue().encode()


def classify(raw):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8")), delimiter="\t")
    require(reader.fieldnames == FIELDS, "wrong review columns")
    found, counts = {}, Counter()
    for row in reader:
        require(None not in row and all(v and v.strip() == v and not set(v).intersection("\r\t\n")
                                        for v in row.values()), "malformed observation")
        pc, lo, hi = [int(row[k], 16) for k in ("addr", "fde_start", "fde_end")]
        group = row["group"]
        require(pc not in found and lo <= pc < hi and hex(pc) == row["addr"], f"coverage at {pc:#x}")
        require(PROBES.get(group) == row["probe"], f"wrong probe at {pc:#x}")
        require((pc in CHANNELS) == (group == "channels"), f"channel coverage at {pc:#x}")
        require(before(pc, group) == tuple(row[k] for k in ("old_layer", "old_cls", "old_sub")),
                f"wrong baseline at {pc:#x}")
        split = row["sub"] == SPLIT
        role = row["role"]
        require(split == (pc != lo) == role.startswith(("mid-insn(", "block(")), f"fragment at {pc:#x}")
        if pc in BLOCKS:
            parent, end, src = BLOCKS[pc]
            require((lo, hi) == (parent, end) and role == f"block({lo:#x}..{hi:#x}, {src:#x}→{pc:#x})",
                    f"block edge at {pc:#x}")
            evidence = "观测 父 FDE 内的基本块首"
        elif split:
            match = re.fullmatch(r"mid-insn\((0x[0-9a-f]+)\.\.(0x[0-9a-f]+), \+([1-9][0-9]?)@(0x[0-9a-f]+)\)", role)
            require(match is not None, f"instruction at {pc:#x}")
            parent, end, delta, ins = (int(part, 0) for part in match.groups())
            require((lo, hi) == (parent, end) and lo <= ins and ins + delta == pc and delta < 15,
                    f"instruction offset at {pc:#x}")
            evidence = "观测 指令内部起点"
        else:
            evidence = "观测 指令与调用，Linux 名称推断"
            if group == "channels":
                evidence += "，内部类型未定（partial）"
        require(row["cls"] in (STD, GODOT, OTHER), f"non-library class at {pc:#x}")
        found[pc] = dict(cls=row["cls"], sub=row["sub"], layer=PREFIX + group, module="—",
                         name=row["role"], attributed="fragment" if split else "entry",
                         evid=f"{evidence}。见 fixtures/{TSV} 与 tools/{row['probe']}.py")
        counts[group] += 1
    require(counts == SIZES and list(found) == sorted(found), "unexpected review population or order")
    require(BLOCKS.keys() <= found.keys() and sum(r["name"].startswith("mid-insn(") for r in found.values()) == 148,
            "fragment count")
    require(hashlib.sha256(raw).hexdigest() == SHA, "pinned FDE observations changed")
    return found


def entries(root, starts, coverage, previous, manual):
    result = classify((Path(root) / "fixtures" / TSV).read_bytes())
    common = result.keys() & previous.keys()
    require(common == PRIOR.keys(), "unexpected prior L6 coverage")
    for pc in common:
        require(previous[pc] == PRIOR[pc], f"changed v3 attribution at {pc:#x}")
    require(result.keys() <= set(starts), "reviewed site outside Linux denominator")
    require(result.keys().isdisjoint(coverage) and result.keys().isdisjoint(manual),
            "review collides with project or manual rows")
    return result


def check_initial(row, hit):
    # Run after the two heuristic passes, before replacing their results.
    group = hit["layer"].removeprefix(PREFIX)
    pc = int(row["addr"], 16)
    if pc not in PRIOR:
        require(tuple(row[k] for k in ("layer", "cls", "sub")) == before(pc, group),
                f"initial classification changed at {pc:#x}")


def check_projection(live, wanted):
    addrs = {pc for pc, row in live.items() if row["layer"].startswith(PREFIX)}
    require(addrs == wanted.keys(), "FDE review address mismatch")
    for pc, fields in wanted.items():
        require(all(live[pc].get(k) == v for k, v in fields.items()), f"FDE review mismatch at {pc:#x}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--write", action="store_true")
    parser.add_argument("--check-global", action="store_true")
    args = parser.parse_args()
    raw = generate()
    result = classify(raw)
    if args.check_global:
        with (FIX / "global_triage.tsv").open(encoding="utf-8") as f:
            records = list(csv.DictReader((line for line in f if not line.startswith("#")), delimiter="\t"))
        live = {int(r["addr"], 16): r for r in records}
        require(len(live) == len(records) == 13263, "global denominator")
        check_projection(live, result)
    if args.write:
        (FIX / TSV).write_bytes(raw)
    else:
        require((FIX / TSV).read_bytes() == raw, "observations differ from the fixture")
    print(f"Verified {len(result)} starts, including 148 instruction interiors, "
          f"{len(BLOCKS)} block starts and {len(PRIOR)} v3 revisions")


if __name__ == "__main__":
    main()

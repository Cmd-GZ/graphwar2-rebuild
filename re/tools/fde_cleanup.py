#!/usr/bin/env python3
"""Verify the off-denominator cleanup candidates directly against two supplied originals."""

import argparse
import bisect
import csv
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import re
import struct

from acceptance import ROOT, originals, table as ledger, unwind

FIX = ROOT / "re/fixtures"
TABLE = FIX / "fde_cleanup.tsv"
F2 = "0ecdea02a9abac5663ac25e88372384f30bc41989656ba2ff259f3d7bd5df28e"
REVIEW = "2030a9b6653363fea90a6779940ace5d00557452b3d27de15600f130cd6703cf"
PUBLIC = "da821569ff9f1aef3900e161cd76d1788f0765d0aab3e287c83e3050199a2380"
FIELDS = "fde_start fde_end risk scope mechanism family linux_refs linux_edges same_shape mac_refs mac_symbols grade limit".split()


def req(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path, digest=None):
    text = path.read_text(encoding="utf-8")
    if digest:
        req(
            sha256(text.encode()).hexdigest() == digest,
            f"baseline changed: {path.name}",
        )
    return list(
        csv.DictReader(
            (x for x in text.splitlines() if not x.startswith("#")), delimiter="\t"
        )
    )


def cohort():
    source = read(FIX / "v3_task_f2_hrest_rest.tsv", F2)
    pre = [r for r in source if r["verdict"] == "preclass"]
    chosen = {
        int(r["fde_start"], 0): r
        for r in pre
        if r["risk_tier"] == "high"
        or (r["risk_tier"], r["crate_family"]) == ("medium", "game_or_gdext_drop_glue")
    }
    req(
        len(source) == 1232 and len(pre) == 874 and len(chosen) == 75,
        "historical cohort",
    )
    return chosen


def structure(rows, source):
    req(
        [r["fde_start"] for r in rows] == [hex(a) for a in sorted(source)],
        "cohort/order",
    )
    for a, r in zip(sorted(source), rows):
        req(list(r) == FIELDS and all(r.values()), f"schema {a:#x}")
        item = source[a]
        req(
            r["fde_end"] == item["fde_end"] == hex(a + int(item["fde_size"]))
            and r["risk"] == item["risk_tier"],
            f"bounds/risk {a:#x}",
        )
        req(
            r["grade"] == "推断"
            and r["scope"] in {"project-type", "project-field", "library"},
            f"type ceiling {a:#x}",
        )
    return dict(zip(sorted(source), rows))


def targets(ins, data, lo):
    """Find direct references only. Treat address loads separately from calls."""
    for pc, n, op, arg in ins:
        if op in ("call", "jmp", "bl", "b") and arg.lstrip("#").startswith("0x"):
            yield pc, op, int(arg.lstrip("#"), 0)
        elif op == "lea" and "rip" in arg:
            yield pc, op, pc + n + struct.unpack_from("<i", data, pc + n - lo - 4)[0]


def incoming(ctx, picks):
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64

    dec = Cs(CS_ARCH_X86, CS_MODE_64)
    refs = defaultdict(list)
    for lo, n in ctx.fde_ranges:
        data = ctx.read(lo, n)
        ins = list(dec.disasm_lite(data, lo))
        req(ins and sum(v[1] for v in ins) == n, f"partial Linux decode {lo:#x}")
        for pc, op, addr in targets(ins, data, lo):
            if addr in picks:
                refs[addr].append(f"{op}:{pc:#x}")
    for slot, addr in sorted(ctx.rel.items()):
        if addr in picks:
            refs[addr].append(f"slot:{slot:#x}")
    return {a: ",".join(v) for a, v in refs.items()}


def body(ctx, lo, hi):
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

    dec = Cs(CS_ARCH_X86, CS_MODE_64)
    dec.detail = True
    buf = bytearray(ctx.read(lo, hi - lo))
    edges, roles, changes, sites = {}, {}, [], {}
    for i in dec.disasm(bytes(buf), lo):
        here, end = i.address, i.address + i.size
        sites[here] = end
        branch = i.mnemonic.startswith("j") or i.mnemonic == "call"
        if branch and i.operands[0].type == X86_OP_IMM:
            target, kind, off, size = (
                i.operands[0].imm,
                "direct",
                i.imm_offset,
                i.imm_size,
            )
            label = hex(target)
        elif any(
            o.type == X86_OP_MEM and o.mem.base == X86_REG_RIP for o in i.operands
        ):
            target, kind, off, size = end + i.disp, "rip", i.disp_offset, i.disp_size
            label = "@" + hex(target)
            if target in ctx.rel:
                label += ">" + hex(ctx.rel[target])
        else:
            if branch:
                edges.setdefault("*" + i.op_str, here)
            continue
        if lo <= target < hi:
            continue
        if branch:
            edges.setdefault(label, here)
        pos = here - lo + off
        req(
            off and size == 4 and struct.unpack_from("<i", buf, pos)[0] + end == target,
            f"unexpected rel32 {here:#x}",
        )
        buf[pos : pos + 4] = bytes(4)
        changes.append((pos, kind, roles.setdefault((kind, target), len(roles))))
    req(sites and end == hi, f"truncated {lo:#x}")
    return (
        (bytes(buf), tuple(changes)),
        ",".join(f"{p:#x}>{x}" for x, p in edges.items()) or "-",
        sites,
    )


def legacy(ctx):
    from addr_probe import Ctx
    from subprocess import check_output

    path = ROOT / ".reference/steam/2024-07-30/libgraphwarrust.so"
    old = Ctx(path)
    req(
        sha256(old.elf.data).hexdigest()
        == "6eee7bb855d7fc46f6c9e9bb90bb233100b157e10b27c06c8fb9ba07e510db29",
        "historical Linux fingerprint",
    )
    symbols = check_output(
        ["c++filt", "--format=rust"], input=check_output(["nm", "-n", str(path)])
    )

    def named(pc, key):
        req(
            any(
                line.startswith(f"{pc:016x} t ") and key in line
                for line in symbols.decode().splitlines()
            ),
            f"historical symbol {pc:#x}",
        )

    for current, prior, key in [
        (
            0x45F750,
            0x1F8F70,
            "GdCellInner<graphwarrust::graphwar_button::GraphwarButton>",
        ),
        (0x4AF850, 0x167F10, "Option<reqwest::blocking::body::Body>"),
        (0x501280, 0x4BEC70, "Vec<regex_automata::util::pool::inner::CacheLine<"),
    ]:
        named(prior, key)
        req(
            old.owner(prior) == prior
            and body(old, *old.fde_extent(prior))[0]
            == body(ctx, *ctx.fde_extent(current))[0],
            f"historical shape {prior:#x}",
        )
    named(0x4D9AE0, "<alloc::vec::Vec<T,A> as core::ops::drop::Drop>::drop")
    req(
        "0x4bec77>0x4d9ae0" in body(old, *old.fde_extent(0x4BEC70))[1],
        "historical Vec child",
    )
    req(
        "0x3cc82c>0x3ca020" in body(ctx, *ctx.fde_extent(0x3CC7C0))[1],
        "current Vec child",
    )
    print(
        "Linux 2024-07-30: 3 normalized matches including a conflicting button type at 0x1f8f70"
    )


def linux(table, use_legacy=False):
    from addr_probe import Ctx
    from low_fde_sites import DENOM, LINUX

    ctx = Ctx(ROOT / ".reference/game/libgraphwarrust.so")
    req(
        sha256(ctx.elf.data).hexdigest() == LINUX and len(ctx.fde_ranges) == 13430,
        "ELF fingerprint",
    )
    main = ledger(ROOT, "global_triage")
    # Read the pinned Ghidra export as integer opcodes. Never load a fallback pickle.
    originals(ROOT / ".reference", main, unwind(ROOT, main)[0])
    starts = sorted(int(a, 16) for a in main)
    req(sha256(struct.pack("<13263Q", *starts)).hexdigest() == DENOM, "Ghidra set")
    req(
        ctx.rel.get(0x9BAC98) == 0x3C2530
        and ctx.rel.get(0x9BA5A0) == 0x528070
        and ctx.read(0x3C30C1, 6)
        == b"\xff\x15" + struct.pack("<i", 0x9BAC98 - 0x3C30C7),
        "GOT control",
    )
    for slot in (0x955A58, 0x95E1C0, 0x95E1E0):
        req(ctx.read(slot + 8, 16) == struct.pack("<QQ", 32, 8), f"vtable {slot:#x}")
    req(
        ctx.rel.get(0x955A70) == 0x858AE0 and ctx.rel.get(0x95E208) == 0x95E1C0,
        "vtable links",
    )
    for pc, text in [(0x43BAF8, b"0\r\n\r\n"), (0x858AEA, b"AnyValue")]:
        data = ctx.read(pc, 7)
        req(
            data[:2] == b"\x48\x8d"
            and ctx.read(pc + 7 + struct.unpack_from("<i", data, 3)[0], len(text))
            == text,
            f"constant {pc:#x}",
        )
    if use_legacy:
        legacy(ctx)
    history = read(FIX / "fde_review.tsv", REVIEW)
    req(
        not (set(table) & (set(starts) | {int(r["addr"], 0) for r in history})),
        "duplicate entry",
    )
    refs = incoming(ctx, table)
    groups, seen = defaultdict(list), {}
    for a, r in table.items():
        hi = int(r["fde_end"], 0)
        req(ctx.fde_extent(a) == ctx.fde_extent(hi - 1) == (a, hi), f"ELF range {a:#x}")
        req(r["linux_refs"] == refs.get(a), f"Linux incoming {a:#x}")
        shape, edges, sites = body(ctx, a, hi)
        req(r["linux_edges"] == edges, f"Linux outgoing {a:#x}")
        groups[shape].append(a)
        for b in starts[
            bisect.bisect_right(starts, a) : bisect.bisect_left(starts, hi)
        ]:
            seen[b] = (
                a,
                hi,
                next((pc for pc, end in sites.items() if pc < b < end), None),
            )
    for group in groups.values():
        for a in group:
            expected = ",".join(hex(b) for b in group if b != a) or "-"
            req(table[a]["same_shape"] == expected, f"shape {a:#x}")
    old = {
        int(r["addr"], 0): (int(r["fde_start"], 0), int(r["fde_end"], 0))
        for r in history
        if r["group"] == "interior" and int(r["fde_start"], 0) in table
    }
    req(
        {b: (a, hi) for b, (a, hi, pc) in seen.items() if pc} == old
        and len(seen) == len(old),
        "Ghidra interior",
    )
    return Counter(t.split(":")[0] for s in refs.values() for t in s.split(",")), seen


def compact(sym):
    return re.sub(r"(?:\b\w+::)+(?=\w)", "", sym.replace("core::ptr::drop_glue::", ""))


# Caller context distinguishes the type assigned to some identical bodies.
# The terminal compact symbols alone cannot resolve these.
CALL_CONTEXTS = {
    0x418DF0: tuple(
        f"::callbacks::{op}::<graphwarrust::{name}>"
        for op in ("create", "recreate")
        for name in (
            "axis_drawer::AxisDrawer",
            "player_showcase::PlayerShowcase",
            "graphwar_ad_switch::GraphwarAdSwitch",
        )
    ),
    0x419490: ("::graphwar_function_input::GraphwarFunctionInput>",) * 2,
    0x43BB60: ("<clap_builder::error::ErrorInner>",),
    0x419600: ("::callbacks::create::<graphwarrust::entity_drawer::EntityDrawer>",),
    0x43B9F0: (
        "<clap_builder::error::Error>::value_validation",
        "::lifecycle::Packet<()>",
    ),
    0x4801C0: (
        "::graphwar_game_info::GameInfo)>>::reserve_rehash",
        "::LanGameInfoInt)>>::reserve_rehash",
    ),
    0x480270: ("::graphwar_level_manager::LevelData)>>::reserve_rehash",),
}


def machos(table):
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64, CS_ARCH_ARM64, CS_MODE_ARM
    from macos_symbols import Mach, slices

    machines, symbols, parents = {}, defaultdict(set), defaultdict(set)
    for arch, data in slices().items():
        mode = "x" if arch == "x86_64" else "a"
        dec = (
            Cs(CS_ARCH_X86, CS_MODE_64)
            if mode == "x"
            else Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        )
        mc = Mach(arch, data, extra_crates=(b"",))
        machines[mode] = mc, dec
        for sym, addrs in mc.names.items():
            for addr in addrs:
                symbols[mode, addr].add(compact(sym))
                parents[mode, addr].add(sym)
    count, seen = Counter(), {}
    for a, row in table.items():
        found = set()
        tags = row["mac_refs"].split(",")
        contexts = CALL_CONTEXTS.get(a)
        req(len(set(tags)) == len(tags), f"Mac repeated reference {a:#x}")
        for j, tag in enumerate(tags):
            mode, where, edge, label = re.fullmatch(
                r"([xa])/(0x[\da-f]+)([>@=])(0x[\da-f]+)", tag
            ).groups()
            pc, key = int(where, 0), int(label, 0)
            mc, dec = machines[mode]
            start = mc.starts[bisect.bisect_right(mc.starts, pc) - 1]
            buf = mc.span(start)
            ins = list(dec.disasm_lite(buf, start))
            req(
                pc in {i[0] for i in ins} and symbols[mode, key],
                f"unnamed/mid-insn {tag}",
            )
            if edge == ">":
                req(
                    any(
                        p == pc and dst == key
                        for p, op, dst in targets(ins, buf, start)
                    ),
                    f"Mac link {tag}",
                )
            else:
                req(
                    start == key and ((pc == key) == (edge == "=")),
                    f"Mac context {tag}",
                )
            if pc in (0xEE39E, 0x5E58A) and mode == "x":
                dest, part = (
                    (0x108DF0, ">::send")
                    if pc == 0xEE39E
                    else (0x5E4F0, "<InnerCallError>")
                )
                req(
                    (pc, "call", dest) in targets(ins, buf, start)
                    and any(name.endswith(part) for name in symbols[mode, dest]),
                    f"nested callee {tag}",
                )
            if contexts is not None:
                req(
                    len(tags) == len(contexts)
                    and mode == "x"
                    and edge == ">"
                    and any(contexts[j] in name for name in parents[mode, start]),
                    f"Mac caller {a:#x} {tag}",
                )
            found.update(symbols[mode, key])
            count[mode + edge] += 1
            seen[tag] = mode + edge
        req(row["mac_symbols"] == "|".join(sorted(found)), f"Mac names {a:#x}")
    return count, Counter(seen.values())


def validate(path=TABLE):
    return structure(read(path, PUBLIC), cohort())


def negative_controls(rows):
    """Check evidence independently of the frozen annotations' fingerprint."""

    def reject(verify, address, reason, **changes):
        try:
            verify({address: dict(rows[address], **changes)})
        except ValueError as error:
            if not str(error).startswith(reason):
                raise
        else:
            raise ValueError(f"accepted modified evidence {address:#x}: {changes}")

    reject(linux, 0x419490, "Linux incoming", linux_refs=rows[0x43BB60]["linux_refs"])
    reject(machos, 0x419490, "Mac caller", mac_refs=rows[0x43BB60]["mac_refs"])
    reject(
        machos,
        0x4801C0,
        "unnamed/mid-insn",
        mac_refs=rows[0x4801C0]["mac_refs"].replace("0x589d64", "0x589d65"),
    )
    for left, right in ((0x419490, 0x43BB60), (0x419600, 0x43B9F0)):
        reject(
            machos,
            left,
            "Mac caller",
            mac_refs=rows[right]["mac_refs"],
            mac_symbols=rows[right]["mac_symbols"],
        )
    for a in (0x418DF0, 0x4801C0):
        reject(machos, a, "Mac caller", mac_refs=rows[a]["mac_refs"].split(",")[0])
    print("Rejected seven swapped, truncated or misaligned references.")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check",
        action="store_true",
        help="verify the Linux and macOS originals and negative controls",
    )
    mode.add_argument("--check-table", "--structure-only", action="store_true")
    cli.add_argument(
        "--legacy", action="store_true", help="also require the 2024 Linux original"
    )
    cli.add_argument("--table", type=Path, default=TABLE)
    args = cli.parse_args()
    if args.legacy and not args.check:
        cli.error("--legacy requires --check")
    table = validate(args.table)
    for field in ("risk", "scope", "mechanism"):
        print(field, dict(Counter(r[field] for r in table.values())))
    if args.check_table:
        print("SKIP Linux and Mac originals (structure only)")
        return
    refs, seen = linux(table, args.legacy)
    print(
        "Linux 2.0.60",
        dict(refs),
        "Ghidra interiors",
        [f"{b:#x}@{s:#x}" for b, (_, _, s) in seen.items()],
    )
    count, distinct = machos(table)
    print("Mac 2.0.60", dict(count), "unique", dict(distinct))
    groups = defaultdict(set)
    for a, row in table.items():
        if row["same_shape"] != "-":
            key = tuple(sorted([hex(a)] + row["same_shape"].split(",")))
            groups[key].add(row["family"])
    print(
        "same shape",
        len(groups),
        "groups",
        sum(map(len, groups)),
        "FDEs",
        sum(len(v) > 1 for v in groups.values()),
        "groups with different candidate types",
    )
    negative_controls(table)
    print("Verified static anchors only. Linux type assignments remain inferred.")


if __name__ == "__main__":
    main()

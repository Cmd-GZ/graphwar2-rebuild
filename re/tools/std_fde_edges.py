#!/usr/bin/env python3
"""Check ten Linux starts against original FDEs, two Macs and Rust 1.96 libstd.

--player96 adds a comparison with symbols from a 1.96 rebuild.
Two rows in the ledger are inside instructions in other FDEs.
"""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
from pathlib import Path
from subprocess import check_output

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
from campaign_params import Elf, load_relative_relocs
from itch_reference import DYLIB, REF, ROOT, require
from macos_symbols import Mach, slices
from teamwork_std_oracle import image
from v2_task_d12_calls import LinuxElf

LIB = REF / (
    "rust-1.96-comparison/rustup/toolchains/1.96.0-x86_64-unknown-linux-gnu/"
    "lib/rustlib/x86_64-unknown-linux-gnu/lib/libstd-46ee58edabb6fcaa.so"
)
LIB_SHA = "8b1c99f3659278b7ba6af3359819d869a05c897ae07e5b621e2b6df2b0306001"
RUST = b"rustc version 1.96.0 (ac68faa20 2026-05-25)"
IPN = "core::slice::sort::unstable::ipnsort"
QS = "core::slice::sort::unstable::quicksort::quicksort"
HS = "core::slice::sort::unstable::heapsort::heapsort"
THREAD = "<std::thread::id::ThreadId>::new"
COUNTER = THREAD + "::COUNTER"
# start: symbol, BSS target, atomic width, global name, inbound slot, calls / calling FDEs
G1 = {
    0x8F4710: (THREAD, 0x9C39E8, 8, COUNTER, 0x9BB968, 9, 9),
    0x8F4850: ("<std::sync::mpmc::context::Context>::new", 0x9C39E8, 8, COUNTER, 0x9BB2C8, 47, 39),
    0x905B40: ("std::panic::get_backtrace_style", 0x9C3958, 1, "std::panic::SHOULD_CAPTURE", 0x9BF7D0, 2, 2),
    0x906AD0: ("std::sys::backtrace::lock", 0x9C3A10, 4, "std::sys::backtrace::lock::LOCK", 0x9BF650, 2, 2),
}
# quicksort, tail jmp slot, heapsort, split start, containing PC, stride, Mac type
SORTS = (
    (0x60DE60, 0x9BD4C8, 0x5DB8D0, 0x5DB922, 0x5DB91F, 16, "(u32, usize)"),
    (0x60DA70, 0x9BD4D0, 0x5DBA00, 0x5DBA17, 0x5DBA12, 8, "(u32, u32)"),
)


# The non-recursive callers serve as positive controls for the direct scan.
IPN_CALLS = {0x60DE60: (0x60D8B0, 0x60D958), 0x60DA70: (0x60D740, 0x60D7D6)}
IPN_GOT = {0x60D8B0: (0x9BD6A0, 0x6053D8), 0x60D740: (0x9BD6A8, 0x606422)}
STARTS = {*G1, *IPN_CALLS, *(a for a, _ in IPN_CALLS.values()), *(row[3] for row in SORTS)}


def incoming(e):
    """Recount RIP-relative GOT transfers after checking a known positive."""
    op = next(i for i in e.disasm_fde(0x3C30C1) if i.address == 0x3C30C1)
    require(
        op.mnemonic == "call" and e.rip_target(op) == 0x9BAC98 and e.rel[0x9BAC98] == 0x3C2530, "GOT control"
    )
    slots = {row[4] for row in G1.values()} | {0x9BAC98}
    slots.update(slot for slot, _ in IPN_GOT.values())
    got = defaultdict(list)
    direct = defaultdict(list)
    prefix = "qword ptr [rip"
    text = e.secs[".text"]
    for pc, sz, kind, args in e.md.disasm_lite(e.rd(text["addr"], text["size"]), text["addr"]):
        if kind != "call" and not kind.startswith("j"):
            continue
        if args.startswith("0x") and int(args, 16) in STARTS:
            direct[int(args, 16)].append((pc, kind))
        elif args.startswith(prefix):
            slot = pc + sz + int(args[len(prefix) : -1].replace(" ", "") or "0", 16)
            if slot in slots:
                require(kind == "call", f"unexpected transfer at {pc:#x}")
                got[slot].append(pc)
    require(0x3C30C1 in got[0x9BAC98], "scan missed the known indirect call")
    require(pc + sz == text["addr"] + text["size"], "short text scan")
    for q, _, _, split, *_ in SORTS:
        parent, jump = IPN_CALLS[q]
        require(e.fde_of(jump)[0] == parent and (jump, "jmp") in direct[q], "ipnsort transfer")
        require(parent in e.fde_map and q in e.fde_map, "parent FDE")
        slot, pc = IPN_GOT[parent]
        require(e.rel_by_target[parent] == [slot] and got[slot] == [pc], "ipnsort GOT")
        require(not direct[parent] and len(direct[q]) == 2, "sort transfer count")
        print(f"{pc:#x} -> {slot:#x} -> {parent:#x}")
        require(not direct[split] and not e.rel_by_target.get(split), "unexpected interior reference")
    for a, (_, _, _, _, slot, n, k) in G1.items():
        require(not direct[a], f"direct reference to {a:#x}")
        section = e.secs[".got"]
        require(0 <= slot - section["addr"] <= section["size"] - 8, "slot outside GOT")
        owners = {e.fde_of(pc)[0] for pc in got[slot]}
        require(e.rel_by_target[a] == [slot] and (len(got[slot]), len(owners)) == (n, k), hex(a))
        print(f"{a:#x} GOT {slot:#x} calls={n} caller-FDEs={k}")


def linux_sorts(e):
    for q, slot, heap, split, start, width, _ in SORTS:
        parent = e.disasm_fde(q)
        ipn, jump = IPN_CALLS[q]
        require(e.callees_of(ipn) == {q}, "ipnsort target")
        tail = parent[-1]
        require(tail.mnemonic == "jmp" and e.rip_target(tail) == slot and e.rel[slot] == heap, hex(q))
        require(any(i.mnemonic == "call" and i.op_str == hex(q) for i in parent), "quicksort recursion")
        require(e.fde_of(split)[0] == heap and split not in e.fde_map, "unexpected split")
        body = {i.address: i for i in e.disasm_fde(heap)}
        require(start < split < start + body[start].size, "split at instruction boundary")
        if width == 16:
            require((body[0x5DB94C].mnemonic, body[0x5DB94C].op_str) == ("shl", "r9, 4"), "16 B stride")
            field = body[0x5DB958].operands[1]
        else:
            field = body[0x5DBA6D].operands[1]
            require(field.mem.scale == 8, "8 B stride")
        require(field.mem.disp == field.size == width // 2, "second element field")
        print(
            f"{ipn:#x}@{jump:#x} -> {q:#x}@{tail.address:#x} -> {slot:#x} -> {heap:#x} stride={width} "
            f"{split:#x} inside {start:#x} {body[start].mnemonic} +{split - start}/{body[start].size}"
        )


def partial_order(ty):
    return f"::<{ty}, <{ty} as core::cmp::PartialOrd>::lt>"


def macs(e, path):
    for arch, data in slices(path).items():
        m = Mach(arch, data, extra_crates=(b"core", b"std"))
        if arch == "x86_64":
            md, call, jump = e.md, "call", "jmp"
        else:
            md, call, jump = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN), "bl", "b"

        def edge(a, kind, b):
            (pc,) = [
                pc
                for pc, _, op, dst in md.disasm_lite(m.span(a), a)
                if op == kind and dst.lstrip("#") == hex(b)
            ]
            return pc

        for *_, ty in SORTS:
            args = partial_order(ty)
            q, heap = m.one(QS + args), m.one(HS + args)
            ipn = m.one(IPN + args)
            edge(q, call, q)
            print(
                f"{arch} {ty} ipnsort {ipn:#x}@{edge(ipn, jump, q):#x} -> quicksort {q:#x}@{edge(q, jump, heap):#x} -> heapsort {heap:#x}"
            )
        for name, _, _, state, *_ in G1.values():
            a = m.one(name)
            if state == COUNTER:
                edge(a, call, m.one(THREAD + "::exhausted"))
            print(f"{arch} {a:#x} {name}")


def symbols(path):
    named, by_size = defaultdict(set), defaultdict(lambda: defaultdict(list))
    for line in check_output(["nm", "-SnC", "--defined-only", path], text=True).splitlines():
        cols = line.split(maxsplit=3)
        if len(cols) != 4:
            continue
        va, size, kind, name = cols
        addr = int(va, 16)
        named[name].add(addr)
        if kind in ("t", "T", "W"):
            by_size[int(size, 16)][addr].append(name)
    return named, by_size


def atomic(e, a, raw, state, width):
    (cmp,) = [i for i in e.md.disasm(raw, a) if i.mnemonic == "lock cmpxchg"]
    require(e.rip_target(cmp) == state and cmp.operands[0].size == width, f"CAS at {a:#x}")


def compare(e, path, player=False):
    """Compare all same-length text symbols. Recheck atomic and tail targets separately."""
    raw = path.read_bytes()
    require(RUST in raw and (player or sha256(raw).hexdigest() == LIB_SHA), f"wrong reference {path}")
    elf = Elf(raw)
    rel = load_relative_relocs(elf)
    names, groups = symbols(path)
    wants = {a: row[0] for a, row in G1.items()}
    if player:
        # Legacy mangling omits type arguments. In v0, require the precise
        # tuple and comparison for every member of both chains.
        typed = any(name.startswith(IPN + "::<(") for name in names)
        for q, _, h, _, _, _, ty in SORTS:
            suffix = partial_order(ty) if typed else ""
            wants.update({q: QS + suffix, h: HS + suffix, IPN_CALLS[q][0]: IPN + suffix})
    matches = {}
    for a, name in wants.items():
        size = e.fde_map[a] - a
        body = e.rd(a, size)
        key, _ = image(e, a, body)
        hits = []
        for va, aliases in groups[size].items():
            pos = elf.va2off(va)
            code = raw[pos : pos + size]
            if image(e, va, code)[0] == key:
                hits.append((va, aliases, code))
        require(len(hits) == 1 and hits[0][1] == [name],
                f"non-unique or missing {name} for {a:#x}: {[aliases for _, aliases, _ in hits]}")
        va, _, code = hits[0]
        matches[a] = va
        if a in G1:
            _, state, width, var, *_ = G1[a]
            (dst,) = names[var]
            bss = e.secs[".bss"]
            require(0 <= state - bss["addr"] <= bss["size"] - width, "state outside BSS")
            atomic(e, a, body, state, width)
            atomic(e, va, code, dst, width)
            if var == COUNTER:
                (exhausted,) = names[THREAD + "::exhausted"]
                require(
                    0x90A9E0 in e.callees_of(a)
                    and any(
                        i.mnemonic == "call" and i.op_str == hex(exhausted) for i in e.md.disasm(code, va)
                    ),
                    "counter overflow path",
                )
        print(f"{a:#x} normalized {size} B -> {va:#x} {name}")
    if player:
        for q, _, heap, *_ in SORTS:
            pos = elf.va2off(matches[q])
            tail = list(e.md.disasm(raw[pos : pos + e.fde_map[q] - q], matches[q]))[-1]
            require(rel[e.rip_target(tail)] == matches[heap], "player heapsort edge")
            ipn, _ = IPN_CALLS[q]
            ip = matches[ipn]
            pos = elf.va2off(ip)
            require(
                any(
                    i.mnemonic == "jmp" and i.op_str == hex(matches[q])
                    for i in e.md.disasm(raw[pos : pos + e.fde_map[ipn] - ipn], ip)
                ),
                "player quicksort edge",
            )


def check_global(path):
    with path.open(encoding="utf-8") as f:
        rows = list(csv.DictReader((line for line in f if not line.startswith("#")), delimiter="\t"))
    cls = {int(r["addr"], 16): r["cls"] for r in rows}
    require(len(rows) == len(cls) == 13263, "global denominator")
    require(all(row[2] not in cls for row in SORTS), "heapsort starts outside denominator")
    stale = [hex(a) for a in sorted(STARTS) if cls.get(a) != "na:std-mono"]
    require(not stale, f"stale global classes: {stale}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--libstd", type=Path, default=LIB)
    p.add_argument("--player96", type=Path, help="unstripped Linux 1.96.0 ordinary control")
    p.add_argument("--check-global", action="store_true", help="also require updated global triage classes")
    opt = p.parse_args()
    e = LinuxElf(REF / "game/libgraphwarrust.so")
    require(
        RUST in e.data
        and any(
            file.endswith("/std/src/thread/id.rs") and (line, col) == (38, 13)
            for file, line, col in e.fn_locations(0x90A9E0)
        ),
        "Linux thread ID failure",
    )
    incoming(e)
    linux_sorts(e)
    macs(e, REF / "macos" / DYLIB)
    compare(e, opt.libstd)
    if opt.player96:
        compare(e, opt.player96, True)
    else:
        print("No --player96 supplied, extra compiled comparison not run")
    require(len(STARTS) == 10, "unexpected coverage")
    if opt.check_global:
        check_global(ROOT / "fixtures/global_triage.tsv")
    print("Checked ten starts, including two instruction interiors")


if __name__ == "__main__":
    main()

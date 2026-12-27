#!/usr/bin/env python3
"""Offline Linux x86-64 libm callers. Uses ELF files only, never dlopen.

Run under .reference/venv/bin/python -B, from the project root.
First input is always the SHA-pinned Linux reference. Pass unstripped
native controls before stripped Zig libraries to label matching FDEs.
"""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import io
from collections import defaultdict
from hashlib import sha256
import os
from pathlib import Path
import re
import struct
import subprocess

from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RIP

from replay_clock_disasm import Elf

REFERENCE = Path(__file__).resolve().parents[2] / ".reference/game/libgraphwarrust.so"
ORIG_SHA = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
TRACKED = {"exp", "log", "pow", "log10", "expf", "logf"}
MATH = {"exp", "log", "pow"}
CONTROL = 0x9BAC98
REF_NAMES = {
    0x4625B0: "normal sampler",
    0x4EB920: "evaluate_token",
    0x4EB9D0: "evaluate_recursive",
    0x4EBBE0: "simplify_recursive",
    0x4BFE10: "GraphwarAudioControl::process",
    0x7365A0: "WelsEnc::RcCalculateIdrQp",
    0x7368C0: "WelsEnc::RcCalculatePictureQp",
    0x3F1E50: "GraphwarObstacleManager::generate_obstacles",
    0x4EE0E0: "FunctionRandomizer::adjust_tokens",
    0x4EE720: "FunctionRandomizer::mutate_fine_tune",
    0x4EF020: "FunctionRandomizer::create_random_region",
}
SAVED = {"rbp", "rbx", "r12", "r13", "r14", "r15"}
ENV = dict(os.environ, LC_ALL="C")


def require(value, context):
    if not value:
        raise ValueError(context)


def imports(dyn, rel):
    """Read ELF version index, provider name, relocation index and slot independently."""
    providers = {}
    for block in dyn.split("File: ")[1:]:
        for name, ix in re.findall(r"Name: (\S+)\s+Flags: \w+\s+Version: (\d+)", block):
            require(ix not in providers, (ix, name))
            providers[ix] = (block.split()[0], name)
    symbols = {}
    for idx, sym, ix in re.findall(r"^\s*(\d+):.*?\bUND\s+(\S+) \((\d+)\)", dyn, re.M):
        name, _, version = sym.partition("@")
        if name in TRACKED:
            require(providers[ix] == ("libm.so.6", version), ("provider", sym, ix, providers[ix]))
            require(version.startswith("GLIBC_"), version)
            symbols[int(idx)] = sym
    slots = {}
    for match in re.finditer(r"^([0-9a-f]+)\s+([0-9a-f]+)\s+R_X86_64_(\w+)\s+\w+\s+(\S+)", rel, re.M):
        addr, raw, kind, sym = match.groups()
        idx = int(raw, 16) >> 32
        if idx in symbols or sym.partition("@")[0] in TRACKED:
            require(
                kind in ("GLOB_DAT", "JUMP_SLOT") and symbols.get(idx) == sym, ("relocation", addr, sym, idx, kind)
            )
            slots[int(addr, 16)] = (sym, kind)
    require(set(symbols.values()) == {s for s, _ in slots.values()}, ("slot coverage", symbols, slots))
    require(MATH <= {s.partition("@")[0] for s in symbols.values()}, ("missing math", symbols))
    return slots


def names(path):
    header = subprocess.check_output(["readelf", "-WS", path], env=ENV)
    if b".symtab " not in header:
        return {}
    nm = subprocess.check_output(["nm", "-n", "-C", "--defined-only", path], text=True, env=ENV)
    out = {}
    for addr, sym in re.findall(r"^([0-9a-f]+) [tTwW] (.*)$", nm, re.M):
        sym = re.sub(r"(?<=\w)\[[0-9a-f]{1,16}\](?=::)|::h[0-9a-f]{16}$", "", sym)
        if "rand_distr::normal::StandardNormal " in sym and "::sample" in sym:
            sym = "StandardNormal::sample"
        if "rand_distr::normal::Normal<" in sym and "::sample" in sym:
            sym = "Normal::sample"
        sym = sym.split("(")[0]
        out[int(addr, 16)] = sym.removeprefix("gw2_rebuild::").removeprefix("<gw2_rebuild::").replace(">::", "::")
    return out


def disasm_targets(path, slots):
    # GNU objdump provides independent instruction boundaries, incl. .plt and
    # .text. Keep numeric RIP references, not potentially wrong nearest labels.
    pat = "# +(" + "|".join(f"{s:x}" for s in slots) + ")( |$)"
    with subprocess.Popen(
        ["objdump", "-dw", "-Mintel", "--no-show-raw-insn", path], stdout=subprocess.PIPE, env=ENV
    ) as proc:
        text = subprocess.check_output(["grep", "-E", pat], stdin=proc.stdout, env=ENV, text=True)
        require(proc.wait() == 0, "objdump")
    refs = {}
    for line in text.splitlines():
        m = re.match(r"\s*([0-9a-f]+):.*#\s+([0-9a-f]+)", line)
        require(m, line)
        refs[int(m[1], 16)] = int(m[2], 16)
    return refs


def rip_slots(ins):
    return [
        ins.address + ins.size + o.mem.disp
        for o in ins.operands
        if o.type == X86_OP_MEM and o.mem.base == X86_REG_RIP
    ]


def basic_slots(elf, slots):
    # Independent second scan of the usual RIP-relative GPR loads, calls
    # and tail-jumps. Require agreement with objdump, avoid a negative from
    # an unsupported decoder or an empty listing.
    refs = {}
    pattern = rb"(?=(\xff[\x15\x25]|[\x48\x4c]\x8b[\x05\x0d\x15\x1d\x25\x2d\x35\x3d])(.{4}))"
    for sec in (".text", ".plt", ".plt.got", ".plt.sec", "__lcxx_override", ".init", ".fini"):
        if sec not in elf.by_name:
            continue
        region = elf.by_name[sec]
        base = region["addr"]
        data = elf.read(base, region["size"])
        for hit in re.finditer(pattern, data, re.S):
            ptr = base + hit.end(2) + struct.unpack("<i", hit[2])[0]
            if ptr in slots:
                refs[base + hit.start()] = ptr
    return refs


def branch_users(elf, destinations):
    """Direct rel32 call/jump and RIP-relative call/jump via RELATIVE slots."""
    ptrs = {p: t for p, (kind, t) in elf.relocs.items() if kind == 8 and t in destinations}
    region = elf.by_name[".text"]
    base = region["addr"]
    text = elf.read(base, region["size"])
    refs = defaultdict(list)
    for m in re.finditer(rb"(?=([\xe8\xe9]|\xff[\x15\x25])(.{4}))", text, re.S):
        dest = base + m.end(2) + struct.unpack("<i", m[2])[0]
        target = ptrs.get(dest) if len(m[1]) == 2 else dest
        if target not in destinations:
            continue
        va = base + m.start()
        a, b = elf.func_of(va)
        require(a is not None, ("missing branch FDE", hex(va)))
        code = [ins for ins in elf.dis(a, b - a) if ins.address == va]
        require(len(code) == 1 and code[0].mnemonic in {"call", "jmp"}, ("branch boundary", hex(va)))
        ins = code[0]
        require(rip_slots(ins) == [dest] if len(m[1]) == 2 else ins.operands[0].imm == dest, hex(va))
        refs[target].append((va, a, dest))
    return refs


def alias(reg):
    if reg in {"rbx", "ebx", "bx", "bh", "bl"}:
        return "rbx"
    if reg in {"rbp", "ebp", "bp", "bpl"}:
        return "rbp"
    return re.sub(r"^(r1[2-5])[dwb]$", r"\1", reg)


def successors(ins):
    if ins.mnemonic.startswith("j"):
        require(ins.operands[0].type == X86_OP_IMM, ("indirect jump in normal", hex(ins.address)))
        yield ins.operands[0].imm
    if ins.mnemonic not in ("jmp", "ret", "ud2", "int3"):
        yield ins.address + ins.size


def register_calls(code, load):
    """Definite register copy propagation in a sampler, SysV callee-saved only."""
    reg = load.reg_name(load.operands[0].reg)
    require(load.mnemonic == "mov" and reg in SAVED, (load.mnemonic, reg))
    start = min(code)
    states = {start: frozenset()}
    todo = [start]
    while todo:
        pos = todo.pop()
        ins = code[pos]
        live = states[pos] - {alias(ins.reg_name(r)) for r in ins.regs_access()[1]}
        if pos == load.address:
            live |= {reg}
        elif ins.mnemonic == "mov" and all(o.type == X86_OP_REG and o.size == 8 for o in ins.operands):
            dst, src = [ins.reg_name(o.reg) for o in ins.operands]
            if src in states[pos] and dst in SAVED:
                live |= {dst}
        for nxt in successors(ins):
            if nxt not in code:
                continue
            merged = live & states.get(nxt, live)
            if states.get(nxt) != merged:
                states[nxt] = merged
                todo.append(nxt)
    calls = []
    for pos, ins in code.items():
        if ins.mnemonic == "call" and ins.operands[0].type == X86_OP_REG:
            if ins.reg_name(ins.operands[0].reg) in states.get(pos, ()):
                calls.append(pos)
    require(calls, ("unresolved register load", hex(load.address), reg))
    return calls


def normalized(code):
    out = bytearray()
    for ins in code.values():
        data = ins.bytes[:]
        if rip_slots(ins):
            # RIP-relative addresses always use disp32, even if Capstone 5
            # reports a 2-byte displacement after an operand-size prefix.
            off = ins.disp_offset
            require(
                0 < off <= len(data) - 4
                and off == ins.modrm_offset + 1
                and data[off - 1] & 0xC7 == 5
                and struct.unpack_from("<i", data, off)[0] == ins.disp,
                ("RIP displacement", hex(ins.address)),
            )
            data[off : off + 4] = bytes(4)
        if ins.mnemonic in {"call", "jmp"} and ins.operands[0].type == X86_OP_IMM:
            if ins.operands[0].imm not in code:
                data[ins.imm_offset : ins.imm_offset + ins.imm_size] = bytes(ins.imm_size)
        out += data
    return sha256(out).hexdigest()


PROFILES = {
    "legacy": ("GLIBC_2.2.5", "GLIBC_2.2.5"),
    "modern": ("GLIBC_2.29", "GLIBC_2.29"),
    "mixed": ("GLIBC_2.2.5", "GLIBC_2.29"),
}


def check_calls(im, frames, users, observed, tables, reference, expected):
    # Classify by resolved edges and read-only bytes, independent of Rust
    # symbols. For these builds both parsers recurse and only one calls
    # evaluate_token. Each normal sampler references *both* 257-element tables.
    samplers, methods = [], {}
    sampler_versions, eval_versions = set(), set()
    tokens = [
        a
        for a, calls in observed.items()
        if "pow" in {n for n, _ in calls} and all(parent != a for _, parent, _ in users[a])
    ]
    require(len(tokens) == 1, ("independent token entry", tokens))
    token = tokens[0]
    for a, calls in observed.items():
        names = {n for n, _ in calls}
        if not (names & MATH):
            continue
        sites = {ptr for instr in frames[a].values() for ptr in rip_slots(instr)}
        candidates = sites | {im.deref(ptr) for ptr in sites}
        matches = {
            data: addr for addr in candidates if addr is not None and (data := im.read(addr, 257 * 8)) in tables
        }
        versions = {v for n, v in calls if n in MATH}
        recursive = any(parent == a for _, parent, _ in users[a])
        if matches:
            require(
                set(matches) == set(tables) and names == {"exp", "log"} and not recursive,
                ("sampler", hex(a), names, len(matches)),
            )
            pcs = [va for va, _, _ in users[a]]
            require(pcs, ("sampler missing callers", hex(a)))
            print(
                f"  SAMPLER {a:x} X={matches[tables[0]]:x} F={matches[tables[1]]:x}"
                f" callers={len(pcs)} versions={sorted(versions)}"
            )
            samplers.append(a)
            sampler_versions |= versions
        else:
            require({"exp", "log", "log10"} <= names, ("math shape", hex(a), names))
            if a == token:
                method = "evaluate_token"
            else:
                require(recursive, ("no recursive edges", hex(a)))
                method = (
                    "simplify_recursive" if any(src == a for _, src, _ in users[token]) else "evaluate_recursive"
                )
            require(method == "simplify_recursive" or "pow" in names, ("missing pow", hex(a)))
            require(method not in methods, ("duplicate method", method))
            methods[method] = a
            eval_versions |= versions
    require(set(methods) == {"evaluate_token", "evaluate_recursive", "simplify_recursive"}, methods)
    invocations = sorted(len(users[a]) for a in samplers)
    counts = ([9],) if reference else ([9], [2, 6])
    require(invocations in counts, ("sampler sites", invocations))
    require(
        any(parent == methods["simplify_recursive"] for _, parent, _ in users[methods["evaluate_token"]]),
        ("missing simplify -> token", methods),
    )
    require(
        len(eval_versions) == len(sampler_versions) == 1, ("conflicting versions", eval_versions, sampler_versions)
    )
    found = (next(iter(eval_versions)), next(iter(sampler_versions)))
    actual = next((key for key, val in PROFILES.items() if val == found), None)
    require(
        actual is not None and (expected is None or actual == expected), ("wrong profile", found, actual, expected)
    )
    print(f"  PROFILE {actual} " + " ".join(f"{k}={v:x}" for k, v in sorted(methods.items())))


def check(path, known, tables, reference=False, expected=None):
    im = Elf(path)
    digest = sha256(im.data).hexdigest()
    if reference:
        require(digest == ORIG_SHA, "wrong original")
        tables.extend(im.read(address, 257 * 8) for address in (0x25B428, 0x25AC20))
        expected = "legacy"
    require(all(im.data.count(table) == 1 for table in tables), "missing or duplicate Ziggurat tables")
    print(f"\nELF {path} {digest}", flush=True)
    dyn = subprocess.check_output(["readelf", "-WV", "--dyn-syms", path], env=ENV, text=True)
    rel = subprocess.check_output(["readelf", "-Wr", path], env=ENV, text=True)
    slots = imports(dyn, rel)
    for addr, (sym, kind) in sorted(slots.items()):
        print(f"  {addr:x} {kind} libm.so.6 {sym}")
    watch = set(slots)
    if reference:
        require(im.relocs[CONTROL] == (8, 0x3C2530), "control slot")
        watch.add(CONTROL)
    refs = disasm_targets(path, watch)
    raw = basic_slots(im, watch)
    require(refs == raw, ("RIP scan mismatch", refs.items() ^ raw.items()))
    if reference:
        require({va for va, slot in refs.items() if slot == CONTROL} == {0x3C30C1, 0x3E2D35}, "positive control")
        refs = {va: p for va, p in refs.items() if p != CONTROL}
    require(set(refs.values()) == set(slots), ("unreferenced slot", set(slots) - set(refs.values())))
    syms = REF_NAMES if reference else names(path)
    labels = {}
    frames = {}
    records = []

    def label(a):
        if a not in labels:
            f = normalized(frames[a])
            if a in syms:
                labels[a] = syms[a]
                if not reference:
                    known[f].add(syms[a])
            elif len(known[f]) == 1:
                labels[a] = "~" + next(iter(known[f]))
            else:
                labels[a] = "?"
        return labels[a]

    targets = set()
    for va, slot in sorted(refs.items()):
        sym, kind = slots[slot]
        if kind == "JUMP_SLOT":
            require(im.sec_of(va) == ".plt", (sym, hex(va)))
            entry = next(im.dis(va, 7))
            require(entry.mnemonic == "jmp" and rip_slots(entry) == [slot], hex(va))
            targets.add(va)
            records.append((va, va, "plt", sym, [va]))
            continue
        a, b = im.func_of(va)
        require(a is not None, ("missing FDE", hex(va)))
        if a not in frames:
            frames[a] = {ins.address: ins for ins in im.dis(a, b - a)}
            require(sum(x.size for x in frames[a].values()) == b - a, ("short FDE", hex(a)))
        code = frames[a]
        ins = code[va]
        require(rip_slots(ins) == [slot], ("bad slot", hex(va)))
        if ins.mnemonic in {"call", "jmp"}:
            op, calls = ins.mnemonic, [va]
        else:
            op, calls = "mov-" + ins.reg_name(ins.operands[0].reg), register_calls(code, ins)
        records.append((a, va, op, sym, calls))
        if sym.partition("@")[0] in MATH:
            targets.add(a)
    users = branch_users(im, targets)
    observed = defaultdict(set)
    for a, va, op, sym, calls in records:
        name, _, version = sym.partition("@")
        owner = label(a) if op != "plt" else name + "@plt"
        observed[a].add((name, version))
        boundary = "PLT" if op == "plt" else "FDE"
        print(f"  {boundary} {a:x} {owner} {va:x} {op} {sym} -> " + ",".join(f"{k:x}" for k in calls))
    for a in sorted(targets):
        parents = [
            f"{pc:x}/{syms.get(p, hex(p))}" + ("" if dest == a else f" via {dest:x}") for pc, p, dest in users[a]
        ]
        print(f"  USERS {a:x} [{len(parents)}]: " + " ".join(parents))
    print(
        f"  SUMMARY slots={len(slots)} refs={len(refs)} targets="
        + " ".join(f"{a:x}/{','.join(sorted(n + '=' + v[6:] for n, v in observed[a]))}" for a in sorted(targets))
    )
    if reference:
        require(
            set(observed) == {0x4625B0, 0x4BFE10, 0x4EB920, 0x4EB9D0, 0x4EBBE0, 0x94ED20, 0x94EF20},
            "reference owners",
        )
        require(
            [va for va, _, _ in users[0x4625B0]]
            == [0x3F1E7D, 0x3F1F66, 0x4EE269, 0x4EE87C, 0x4EEB97, 0x4EEBFA, 0x4EED3B, 0x4EF063, 0x4EF1D7],
            "reference normal callers",
        )
        require([va for va, _, _ in users[0x94EF20]] == [0x736815, 0x736A43], "PLT positive control")
        require([va for va, _, _ in users[0x94ED20]] == [0x6F0E0D, 0x6F0E2E, 0x6F4ACB], "second PLT control")
        require(
            [pcs for own, _, _, _, pcs in records if own == 0x4625B0] == [[0x46268E], [0x46272C, 0x46274A]],
            "reference register dataflow",
        )
    check_calls(im, frames, users, observed, tables, reference, expected)
    return records


def rejected(reason, func, *args, **kw):
    try:
        with redirect_stdout(io.StringIO()):
            func(*args, **kw)
    except ValueError as e:
        require(reason in str(e), (reason, str(e)))
        print("rejected", reason)
        return
    raise ValueError("accepted " + reason)


def negative():
    dyn = subprocess.check_output(["readelf", "-WV", "--dyn-syms", REFERENCE], env=ENV, text=True)
    rel = subprocess.check_output(["readelf", "-Wr", REFERENCE], env=ENV, text=True)
    imports(dyn, rel)
    rejected("provider", imports, dyn.replace("File: libm.so.6", "File: libc.so.6"), rel)
    rejected("relocation", imports, dyn, rel.replace("0000000a00000006", "0000000b00000006"))
    rejected("slot coverage", imports, dyn, "\n".join(row for row in rel.splitlines() if " exp@GLIBC_" not in row))
    orig = Elf(REFERENCE)

    def shape(raw):
        data = bytes.fromhex(raw)
        ins, = orig.md.disasm(data, 0)
        require(ins.size == len(data), "control instruction length")
        return normalized({0: ins})

    # cmp word ptr [rip+disp32], imm16. Retain the immediate and non-RIP offsets.
    rip = shape("66 81 3d 78 56 34 12 ab cd")
    require(rip == shape("66 81 3d 78 56 cc ff ab cd"), "RIP high bytes")
    require(rip != shape("66 81 3d 78 56 34 12 aa cd"), "RIP immediate")
    require(shape("66 81 7b 11 ab cd") != shape("66 81 7b 12 ab cd"), "base displacement")
    base = 0x4625B0
    f = {i.address: i for i in orig.dis(base, dict(orig.fde_table())[base] - base)}
    require(register_calls(f, f[0x4625DC]) == [0x46268E], "exp control")
    code = bytearray(orig.read(base, dict(orig.fde_table())[base] - base))
    pos = 0x46268E - base
    require(code[pos : pos + 3] == bytes.fromhex("41ffd5"), "exp call r13")
    code[pos + 2] = 0xD4
    mutant = {i.address: i for i in orig.md.disasm(code, base)}
    rejected("unresolved register load", register_calls, mutant, mutant[0x4625DC])
    tables = [orig.read(a, 257 * 8) for a in (0x25B428, 0x25AC20)]
    rejected("missing or duplicate Ziggurat tables", check, REFERENCE, defaultdict(set),
             [tables[0][1:] + b"\xff", tables[1]])
    rejected("wrong profile", check, REFERENCE, defaultdict(set), tables, expected="modern")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path, nargs="*")
    parser.add_argument("--expect", help="comma-separated legacy, mixed, modern, one per extra ELF")
    parser.add_argument("--negative", action="store_true", help="exercise the reference rejection controls")
    args = parser.parse_args()
    expected = args.expect.split(",") if args.expect else [None] * len(args.elf)
    if len(expected) != len(args.elf) or any(e is not None and e not in PROFILES for e in expected):
        parser.error("--expect must specify one of legacy, mixed, modern per extra ELF")
    known = defaultdict(set)
    tables = []
    check(REFERENCE, known, tables, True)
    for path, expect in zip(args.elf, expected, strict=True):
        check(path, known, tables, expected=expect)
    if args.negative:
        negative()
    print("PASS static calls", len(args.elf) + 1)


if __name__ == "__main__":
    main()

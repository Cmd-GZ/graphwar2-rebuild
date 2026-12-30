"""Linux 2.0.60 low FDEs: call-site paths, cleanup arguments and named controls."""

import argparse
from collections import Counter, defaultdict
import csv
from functools import lru_cache
import hashlib
import io
from pathlib import Path
import re
import struct
import subprocess

from addr_probe import Ctx, ghidra_starts
from f2_packet import fdes, pads
from f2_tls import MASK, norm
from fde_dependency_x64 import direct, reachable, slot
from linux_history_names import LINUX
import low_fde_sites as low
from low_fde_groups import verify_subjects
from low_fde_sites import req
from macos_symbols import normalize_path
from player_machine import player_elf_machines, rustc_196

# Selection only. These eight have prior records or a stub flag.
OMIT = {0x57C3F0, 0x57DCA0, 0x6D5980, 0x6DD410, 0x839410, 0x83DF50, 0x8C2870, 0x8CFCC0}
FREE = 0x9BA5A0
DEBUG = {0x5433B0, 0x8295D0, 0x829680, 0x829730}
BRACKET = 0x6A7280
NAMED_HELPERS = {
    0x923430: "<core::fmt::Formatter>::debug_tuple_field1_finish",
    0x9254AB: "core::panicking::panic_in_cleanup",
    0x92DC60: "<core::net::ip_addr::Ipv4Addr as core::fmt::Display>::fmt",
    0x92F250: "<str as core::fmt::Display>::fmt",
    0x6A5360: "url::host::write_ipv6",
}


def select(c):
    starts = ghidra_starts()
    low.validate(c, starts)
    fixtures = Path(low.__file__).resolve().parents[1] / "fixtures"
    slots = set(c.rel.values())
    selected = {}
    for a, row in low.cohort(fixtures / "v3_task_f2_hrest_rest.tsv").items():
        n = int(row["fde_size"])
        if (
            150 <= n <= 255
            and n != 208
            and a not in slots
            and not any(a < x < a + n for x in starts)
        ):
            selected[a] = n
    req(len(selected) == 90 and OMIT <= selected.keys(), "low FDE input")
    return {a: selected[a] for a in sorted(selected.keys() - OMIT)}


def dest(c, i):
    x = direct(i)
    if x is not None:
        return x
    s = slot(i)
    return c.rel.get(s, s) if i[2] in ("jmp", "call") else s


def incoming(c, selected):
    refs = defaultdict(list)
    text = c.elf.sec(".text")
    lo = text["addr"]
    control = False
    scanned = 0
    for p, n in c.fde_ranges:
        if not lo <= p < lo + text["size"]:
            continue
        scanned += 1
        for i in low.instructions(c, p, p + n):
            a, z, m, arg = i
            if not (m == "call" or m.startswith("j") or "rip" in arg):
                continue
            target = dest(c, i)
            if a == 0x3C30C1:
                control = m == "call" and slot(i) == 0x9BAC98 and target == 0x3C2530
            if target in selected and not p <= target < p + n:
                refs[target].append((p, a - p, m))
    req(
        control and scanned == 13426 and set(refs) == set(selected),
        "incoming references and GOT control",
    )
    return refs


def check_deallocator(c):
    req(c.rel.get(FREE) == 0x528070, "deallocator slot")
    (i,) = low.instructions(c, 0x528070, 0x528075)
    (j,) = low.instructions(c, 0x8F3620, 0x8F3626)
    req(
        i[2] == j[2] == "jmp" and direct(i) == 0x8F3620 and slot(j) == 0x9BE1F0,
        "tail jumps",
    )
    rel = subprocess.check_output(["readelf", "-Wr", LINUX], text=True)
    req(
        re.search(r"(?m)^0*9be1f0\s+.*R_X86_64_GLOB_DAT.*free@GLIBC_2.2.5", rel),
        "free import",
    )


def third_arg(c, a, n):
    # Nearest explicit write in the linear suffix, not a path-sensitive SSA proof.
    seq = list(MASK.disasm(c.read(a, n), a))
    code = {i[0]: i for i in low.instructions(c, a, a + n)}
    for idx, i in enumerate(seq):
        row = (i.address, i.size, i.mnemonic, i.op_str)
        if i.mnemonic not in ("call", "jmp"):
            continue
        op = i.mnemonic
        if slot(row) != FREE:
            reg = i.op_str
            if op != "call" or reg not in ("r12", "r13", "rbp"):
                continue
            family = {
                "r12": ("r12", "r12d", "r12w", "r12b"),
                "r13": ("r13", "r13d", "r13w", "r13b"),
                "rbp": ("rbp", "ebp", "bp", "bpl"),
            }[reg]
            loads = []
            for j in seq[:idx]:
                if not any(j.reg_name(r) in family for r in j.regs_access()[1]):
                    continue
                req(
                    j.mnemonic == "mov"
                    and slot(code[j.address]) == FREE
                    and j.op_str.startswith(reg + ", "),
                    f"clobbered {reg}",
                )
                if i.address in reachable(code, j.address):
                    loads.append(j.address)
            req(len(loads) == 1, "deallocator register load")
            op = f"{reg}<-{loads[0] - a:x}"
        for j in reversed(seq[:idx]):
            req(
                j.mnemonic not in ("call", "ret") and not j.mnemonic.startswith("j"),
                f"rdx not local {i.address:x}",
            )
            if not {"edx", "rdx"} & {j.reg_name(r) for r in j.regs_access()[1]}:
                continue
            req(j.mnemonic == "mov", hex(j.address))
            arg = j.op_str.split(", ", 1)[1]
            req(
                re.fullmatch(r"1|2|4|8|0x10|qword ptr \[(r12|r15|rbx) \+ 0x10\]", arg),
                arg,
            )
            yield i.address, op, arg.replace("qword ptr ", "").replace(" ", "")
            break
        else:
            raise ValueError(f"unresolved rdx {i.address:x}")


def via_table(c, code, roots, address):
    # Resolve a single range-checked, signed-relative switch on a previously
    # unresolved path. Require the guard and dispatch to be adjacent.
    seq = list(code.values())
    for k, i in enumerate(seq):
        if i[0] not in roots or i[2:] != ("jmp", "rax") or k < 6:
            continue
        if seq[k - 2][2:] != ("movsxd", "rax, dword ptr [rcx + rax*4]") or seq[k - 1][
            2:
        ] != (
            "add",
            "rax, rcx",
        ):
            continue
        lea = seq[k - 3]
        if lea[2] != "lea" or not lea[3].startswith("rcx, [rip "):
            continue
        base = slot(lea)
        h = k - 4 - int(seq[k - 4][2:] == ("mov", "rbx, rdi"))
        cmp, ja = seq[h - 1 : h + 1]
        if cmp[2] != "cmp" or cmp[3] not in ("rax, 0xa", "eax, 3") or ja[2] != "ja":
            continue
        req(
            direct(ja) in code and all(u[0] in roots for u in seq[h - 1 : k]),
            "switch guard",
        )
        num = int(cmp[3].split(", ")[1], 0) + 1
        targets = [base + d for d in struct.unpack(f"<{num}i", c.read(base, 4 * num))]
        req(set(targets) <= code.keys(), "switch target boundaries")
        for idx, v in enumerate(targets):
            if address in reachable(code, v):
                return f"{base:x}[{idx}]->{v:x}"
    return ""


def path_reader(c):
    fd = fdes(LINUX)

    @lru_cache(None)
    def paths(p):
        _, end, lsda = fd[p]
        req(c.fde_extent(p) == (p, end), hex(p))
        code = {i[0]: i for i in low.instructions(c, p, end)}
        entry = reachable(code, p)
        clean = set()
        if lsda:
            for _, _, lp, action in pads(c, fd, p):
                if lp and action == 0:
                    req(lp in code, "LSDA landing pad")
                    clean |= reachable(code, lp)
        return code, entry, clean

    def kind(p, a):
        code, entry, clean = paths(p)
        direct_path = ("E" if a in entry else "") + ("U" if a in clean else "")
        if direct_path:
            return direct_path
        for label, roots in [("E", entry), ("U", clean)]:
            switch = via_table(c, code, roots, a)
            if switch:
                return f"{label}@{switch}"
        raise ValueError(f"unresolved {p:x}+{a - p:x}")

    return kind


@lru_cache(None)
def shape(c, a):
    p, end = c.fde_extent(a)
    req(p == a, hex(a))
    raw, masks = norm(c, p, end - p)
    return raw, tuple(masks)


def named_controls(c, pl, path, selected, refs):
    sizes = set(selected.values())
    for a in (
        {p for items in refs.values() for p, _, _ in items}
        | set(NAMED_HELPERS)
        | {0x9245A0}
    ):
        sizes.add(c.fde_extent(a)[1] - a)
    byshape = defaultdict(set)
    for a, n in pl.fde_ranges:
        if n in sizes:
            byshape[shape(pl, a)].add(a)
    names = defaultdict(set)
    for line in subprocess.check_output(
        ["nm", "-SC", "--defined-only", path], text=True
    ).splitlines():
        rec = line.split(maxsplit=3)
        if len(rec) == 4 and rec[2] in ("t", "T", "w", "W"):
            names[int(rec[0], 16)].add(normalize_path(rec[3]))

    def matches(a):
        return byshape.get(shape(c, a), set())

    def linked(a):
        targets = set()
        for p, offset, m in refs[a]:
            for q in matches(p):
                ins = next(low.DECODER.disasm_lite(pl.read(q + offset, 15), q + offset))
                req(ins[2] == m, "same-offset edge")
                target = dest(pl, ins)
                req(target is not None, "player target")
                targets.add(target)
        return targets

    for a, expected in NAMED_HELPERS.items():
        hit = matches(a)
        req(
            len(hit) == 1 and names[next(iter(hit))] == {expected},
            f"named helper {a:x}",
        )
    req(
        len({s for v in matches(0x9245A0) for s in names[v]}) > 1,
        "ambiguous short formatter",
    )
    panic = slot(low.instructions(c, 0x9254AB, 0x9254BF)[2])
    req(c.read(panic, 36) == b"panic in a destructor during cleanup", "cleanup string")
    return matches, linked, names


def check_format(c, a, n):
    code = {i[0] - a: i for i in low.instructions(c, a, a + n)}
    calls = [dest(c, i) for i in code.values() if i[2] in ("call", "jmp")]
    if a in DEBUG:
        req(calls[0] is None and set(calls[1:]) == {0x923430, 0x9245A0}, hex(a))
        calls = calls[1:]
    else:
        req(
            a == BRACKET
            and calls == [0x92DC60, 0x92F250, 0x9245A0, 0x6A5360, 0x9245A0],
            "format sequence",
        )
        for off, v in [(0x58, b"["), (0x8F, b"]")]:
            req(
                code[off][2] == "lea"
                and code[off][3].startswith("rsi, [rip ")
                and c.read(slot(code[off]), 1) == v
                and code[off + 7][2:] == ("mov", "edx, 1"),
                "bracket and one-byte argument",
            )
    return ",".join(f"{x:x}" for x in calls)


def multiplicity(items):
    return "many" if len(items) > 1 else str(len(items))


def run(path, verbose=False):
    req(
        player_elf_machines([path])[path] == 62 and rustc_196(path),
        "named Linux rustc 1.96.0 player",
    )
    c, pl = Ctx(LINUX), Ctx(path)
    c.rd = c.read
    pl.rd = pl.read
    selected = select(c)
    verify_subjects(__file__, selected)
    check_deallocator(c)
    refs = incoming(c, selected)
    route = path_reader(c)
    matches, linked, names = named_controls(c, pl, path, selected, refs)
    print(f"player sha256={hashlib.sha256(pl.elf.data).hexdigest()}")
    output = io.StringIO()
    out = csv.writer(output, delimiter="\t", lineterminator="\n")
    out.writerow(
        [
            "start",
            "bytes",
            "role",
            "incoming",
            "free_site_arg_or_fmt_targets",
            "body_matches",
            "parent_hits",
            "parent_misses",
            "aliases",
            "named_hint",
        ]
    )
    kind, contact, body, site, arg, links = (Counter() for _ in range(6))
    misses = set()
    for a, n in selected.items():
        candidates = matches(a)
        parent = linked(a)
        hits = parent & candidates
        extra = parent - candidates
        aliases = {name for b in candidates for name in names[b]}
        req(
            all(names[b] for b in candidates)
            and not any("gw2_rebuild" in s or "graphwarrust" in s for s in aliases),
            hex(a),
        )
        has_cleanup = False
        incoming_sites = []
        releases = []
        for p, off, m in refs[a]:
            label = route(p, p + off)
            contact[m, label.split("@")[0]] += 1
            has_cleanup |= "U" in label.split("@")[0]
            incoming_sites.append(f"{p:x}+{off:x}:{m}:{label}")
        for pc, op, rdx in third_arg(c, a, n):
            label = route(a, pc)
            site[op if "<-" not in op else "reg", label.split("@")[0]] += 1
            arg[rdx] += 1
            releases.append(f"+{pc - a:x}:{op}:{rdx}:{label}")
        if releases:
            req(
                has_cleanup
                and all(i[2] == "call" for i in refs[a])
                and all(
                    s.startswith("core::ptr::drop_in_place::<")
                    or s.endswith(" as core::ops::drop::Drop>::drop")
                    for s in aliases
                ),
                hex(a),
            )
            evidence = ",".join(releases)
            role = "drop-shape" if candidates else "release"
        else:
            req(
                all(i[2] == "lea" for i in refs[a])
                and all(s.endswith(" as core::fmt::Debug>::fmt") for s in aliases),
                hex(a),
            )
            evidence = check_format(c, a, n)
            role = "debug-shape" if candidates else "format"
        if extra:
            misses.add(a)
            print(
                f"parent control 0x{a:x} ({n}B), hits={len(hits)}, rejected={[(hex(x), pl.fde_extent(x)[1] - x) for x in sorted(extra)]}"
            )
        kind[role] += 1
        body[len(candidates), len(aliases)] += 1
        links[bool(candidates), bool(parent), bool(hits)] += 1
        if verbose:
            print(
                f"{a:x} bodies={len(candidates)} hits={len(hits)} extra={len(extra)}",
                " ; ".join(sorted(aliases)),
            )
        hint = next(iter(aliases)) if len(aliases) == 1 else "-"
        out.writerow(
            [
                f"0x{a:x}",
                n,
                role,
                ",".join(incoming_sites),
                evidence,
                multiplicity(candidates),
                multiplicity(hits),
                len(extra),
                len(aliases),
                hint,
            ]
        )
    req(misses == {0x819170, 0x819270, 0x890300}, "natural negative controls")
    req(
        kind == {"drop-shape": 64, "release": 13, "debug-shape": 4, "format": 1},
        "role counts",
    )
    req(
        contact
        == {("call", "U"): 135, ("call", "EU"): 1, ("call", "E"): 3, ("lea", "E"): 6},
        "incoming sites",
    )
    req(
        site
        == {("jmp", "E"): 78, ("call", "E"): 41, ("call", "U"): 59, ("reg", "E"): 47},
        "release sites",
    )
    print(
        f"roles={kind}\nincoming={contact}\nfree={site}\nrdx={arg}\nbody/parent/intersection={links}"
    )
    print(
        "single address",
        sum(n for (b, s), n in body.items() if b == 1),
        "single normalized name",
        sum(n for (b, s), n in body.items() if s == 1),
    )
    return output.getvalue()


def rejected(name, fn, needle):
    try:
        fn()
    except ValueError as err:
        if needle not in str(err):
            raise
        print(f"rejected {name}: {err}")
    else:
        raise AssertionError(name)


def controls():
    c = Ctx(LINUX)
    c.rd = c.read
    check_deallocator(c)
    check_format(c, BRACKET, 171)
    reader = path_reader(c)
    assert reader(0x7669C0, 0x766D0A) == "U@25c3fc[10]->766d07"
    assert len(list(third_arg(c, 0x5322C0, 163))) == 3
    c.rel[FREE] += 1
    rejected("wrong GOT", lambda: check_deallocator(c), "deallocator slot")
    c.rel[FREE] -= 1
    read = c.read
    c.read = lambda p, n: b"?" if (p, n) == (0x218331, 1) else read(p, n)
    rejected("wrong literal", lambda: check_format(c, BRACKET, 171), "bracket")
    c.read = (
        lambda p, n: read(p, n - 4) + bytes(4)
        if (p, n) == (0x25C3FC, 44)
        else read(p, n)
    )
    rejected(
        "bad table cell",
        lambda: path_reader(c)(0x7669C0, 0x766D0A),
        "switch target boundaries",
    )

    def bad_load(p, n):
        raw = read(p, n)
        if p != 0x5322C0 or n != 163:
            return raw
        b = bytearray(raw)
        b[0x44 + 3] ^= 1
        return bytes(b)

    c.read = bad_load
    rejected(
        "different register load slot",
        lambda: list(third_arg(c, 0x5322C0, 163)),
        "clobbered r13",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player96", type=Path, required=True)
    parser.add_argument("--tsv", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--negative", action="store_true")
    opts = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    if opts.negative:
        controls()
    result = run(opts.player96, opts.verbose)
    if opts.check:
        req(opts.tsv.read_bytes() == result.encode(), "ledger differs")
    else:
        opts.tsv.write_bytes(result.encode())

#!/usr/bin/env python3
"""Offline contact de-duplication checks on PE32+ COFF and .pdata.

Use --player for a Win64 GNU player with the two-step guard, --previous
for one that branches directly on insert. --inline additionally requires
the two loops directly in calculate_shot_results. No DLL is loaded. Both
originals are checked on every invocation. Hash calls are opaque.
"""

import argparse
from collections import defaultdict
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
import re
import subprocess

from capstone import Cs, CS_ARCH_X86, CS_MODE_64

from win_names import PE

ROOT = Path(__file__).resolve().parents[2]

HISTORY = ROOT / ".reference/steam/history/3066842"
ORIGINALS = {
    "2.0.50": (
        "6777726757469505804",
        "05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540",
    ),
    "2.0.60": (
        "5762858361338556007",
        "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
    ),
}
INSERT = {
    "hashbrown::set::HashSet<T,S,A>::insert",
    "hashbrown::map::HashMap<K,V,S,A>::insert",
}
HASH = "core::hash::BuildHasher::hash_one"
RETAIN = "alloc::vec::Vec<T,A>::retain"
BASE = 0x180000000


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def single(xs, label):
    items = list(xs)
    need(len(items) == 1, f"{label}: expected one, got {len(items)}")
    return items[0]


@dataclass(frozen=True)
class Op:
    addr: int
    next: int
    name: str
    args: str

    def target(self):
        need(self.args.startswith("0x"), f"indirect transfer at {self.addr:#x}")
        return int(self.args, 16)


class Image:
    def __init__(self, path, expected):
        self.pe = PE(path)
        self.base = self.pe.image_base
        self.digest = sha256(self.pe.data).hexdigest()
        if expected:
            need(self.digest == expected, f"wrong image {path.name}")
        need(self.pe.machine == 0x8664 and self.pe.chars & 0x2000, "x64 DLL")
        spans = self.pe.pdata_funcs()
        self.ends = {self.base + a: self.base + b for a, b in spans}
        self.names = defaultdict(set)
        lines = subprocess.check_output(
            ["nm", "--defined-only", "-nC", path.resolve()], text=True
        )
        for line in lines.splitlines():
            fields = line.split(None, 2)
            if len(fields) == 3 and fields[1] in ("T", "t"):
                self.names[int(fields[0], 16)].add(fields[2])

    def code(self, entry):
        need(
            entry in self.ends and self.names[entry],
            f"unresolved COFF/.pdata {entry:#x}",
        )
        size = self.ends[entry] - entry
        data = self.pe.read(entry, size)
        ops = {
            a: Op(a, a + z, m, o)
            for a, z, m, o in Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(data, entry)
        }
        need(
            ops and sum(i.next - i.addr for i in ops.values()) == size,
            "incomplete code",
        )
        return ops

    def calls(self, code, names):
        return [
            i
            for i in code.values()
            if i.name == "call"
            and i.args.startswith("0x")
            and self.names.get(i.target(), set()) & names
        ]

    def resolve(self, crate):
        prefix = f"{crate}::graphwar_shot_calculator::GraphwarShotCalculator::"
        parent = single(
            (
                a
                for a, ns in self.names.items()
                if prefix + "calculate_shot_results" in ns
            ),
            "shot",
        )
        here = parent
        chain = []
        for label in [prefix + "remove_duplicate_hits", RETAIN]:
            edges = self.calls(self.code(here), {label})
            if edges:
                site = single(edges, label)
                here = site.target()
                chain.append((site.addr, here))
        code = self.code(here)
        sites = self.calls(code, INSERT)
        need(
            len(sites) == 2 and sites[0].target() == sites[1].target(),
            "two insert calls",
        )
        insert = sites[0].target()
        inner = self.code(insert)
        H = single(self.calls(inner, {HASH}), "insert hash")
        need(H.target() in self.ends, "named key function missing from .pdata")
        # Win64 RCX is &table. EDX is the key value, then spilled for the borrowed key.
        pre = [i for i in inner.values() if i.addr < H.addr]
        spill = single(
            (
                i.args.split(",")[0].split("ptr ")[1]
                for i in pre
                if i.name == "mov"
                and re.fullmatch(r"dword ptr \[rsp \+ 0x\w+\], edx", i.args)
            ),
            "key spill",
        )
        need(
            [(i.name, i.args) for i in pre[-3:]]
            == [
                ("lea", "rbx, [rcx + 0x20]"),
                ("lea", f"rdx, {spill}"),
                ("mov", "rcx, rbx"),
            ],
            "insert args",
        )
        return parent, chain, code, sites, H


def block(code, start):
    """Walk a straight-line path through local jumps until a call or split."""
    part = []
    pc = start
    while len(part) < 80:
        op = code[pc]
        part.append(op)
        if op.name == "jmp":
            pc = op.target()
        elif op.name.startswith(("j", "call", "ret")):
            return part
        else:
            pc = op.next
    raise ValueError(f"unterminated block at {start:#x}")


def contains(ops, m, arg):
    return any(i.name == m and i.args == arg for i in ops)


def get_guard(code, insert, previous):
    # A non-Hit skips the set operation. In the old player it jumps over
    # the insert return test too.
    if previous:
        post = code[insert.next]
        need((post.name, post.args) == ("test", "al, al"), "no previous insert test")
        branch = code[post.next]
        need(branch.name == "je", "previous result branch")
        keep = branch.target()
    else:
        keep = insert.next
    candidates = [
        i
        for i in code.values()
        if i.name == "cmp"
        and i.args.startswith("qword ptr [")
        and code[i.next].name == "jne"
        and code[i.next].target() == keep
    ]
    tag = single(candidates, "Hit guard")
    reg = tag.args.split(", ")[-1]
    prior = [i for i in code.values() if i.addr < tag.addr]
    loaded = contains(prior, "movabs", f"{reg}, 0x8000000000000001")
    via_plus_two = contains(prior, "movabs", "rax, 0x7fffffffffffffff") and contains(
        prior, "lea", reg + ", [rax + 2]"
    )
    need(loaded or via_plus_two, "Hit tag value")
    return tag, code[tag.next].next


def check_arguments(code, old, top, empty, query, group, miss, match, reg):
    """The table whose length is tested also supplies the lookup and insert arguments."""
    if old:
        need(contains(top, "cmp", "qword ptr [rdi + 0x18], 0"), "old table length")
        need(contains(query, "mov", "rcx, qword ptr [rsp + 0x38]"), "old state slot")
        need(
            contains(empty, "mov", "rcx, rdi") and contains(miss, "mov", "rcx, rdi"),
            "old table",
        )
        need(contains(group, "mov", "r8, qword ptr [rdi + 8]"), "old mask")
        need(reg == "edx", "old key register")
    else:
        length = single((i for i in top if i.name == "cmp"), "length test")
        slot = re.fullmatch(r"qword ptr \[rsp \+ (0x\w+)\], 0", length.args)
        need(slot is not None, "length slot")
        base = int(slot[1], 0) - 0x18
        table = f"[rsp + {base:#x}]"
        need(contains(query, "lea", f"rcx, [rsp + {base + 0x20:#x}]"), "lookup state")
        need(
            any(
                i.name == "mov" and i.args.endswith("qword ptr " + table) for i in group
            ),
            "table pointer",
        )
        need(
            any(
                i.name == "mov" and i.args.endswith(f"qword ptr [rsp + {base + 8:#x}]")
                for i in group
            ),
            "mask",
        )
        assign = empty[-2]
        direct = assign.name == "lea" and assign.args == "rcx, " + table
        alias = (
            assign.name == "mov"
            and assign.args.startswith("rcx, ")
            and contains(
                (i for i in code.values() if i.addr < assign.addr),
                "lea",
                assign.args.split(", ")[1] + ", " + table,
            )
        )
        need((direct or alias) and miss[-2] == assign, "table passed to insert")
        need(
            (len(miss) >= 3 and miss[-3] == empty[-3])
            or (reg == "edx" and contains(group, "mov", empty[-3].args)),
            "same inserted key",
        )
    need(
        any(
            i.name == "shl"
            and i.args.endswith(", 2")
            or i.name == "lea"
            and "*4]" in i.args
            for i in match
        ),
        "u32 bucket size",
    )


def phases(code, paths, sites, old):
    first, second = [block(code, x.next) for x in sites]
    need(first[0].name == "inc" and second[0].name == "mov", "insert result unused")
    need(
        sum(i.name == "movdqu" for i in second) == 4
        and contains(second, "shl", "rax, 5"),
        "copy 32 bytes",
    )
    if old:
        need(
            contains(first, "inc", "rbp") and contains(second, "sub", "rax, rsi"),
            "old compact",
        )
        a, b = (block(code, p[5]) for p in paths)
        need(
            contains(a, "mov", "esi, 1") and contains(b, "inc", "rsi"),
            "old deletion count",
        )
        need(contains(code.values(), "mov", "rdi, rdx"), "table pointer")
        stores = [
            i
            for i in code.values()
            if i.name == "lea" and i.args == "rax, [rdi + 0x20]"
        ]
        need(
            len(stores) == 2
            and all(code[i.next].args == "qword ptr [rsp + 0x38], rax" for i in stores),
            "old state address",
        )
    else:
        dst = first[0].args
        advance = code[paths[1][5]]
        if advance not in second:
            # Some release builds recheck the enum tag before drop. Hit
            # has its sign bit set, so JS must skip Path destruction.
            tag = code[paths[1][0]]
            prev = single(
                (op for op in code.values() if op.next == tag.addr), "before tag"
            )
            reg, source = prev.args.split(", ")
            need(
                prev.name == "lea"
                and reg in ("r12", "r13", "r14", "r15", "rbp", "rdi", "rbx")
                and tag.args.startswith(f"qword ptr {source}, "),
                "same record",
            )
            ops = block(code, advance.addr)
            need(
                [(x.name, x.args) for x in ops[:-1]]
                == [("mov", f"rdx, qword ptr [{reg}]"), ("test", "rdx, rdx")]
                and ops[-1].name == "js",
                "Hit skips drop",
            )
            advance = code[ops[-1].target()]
        need(advance in second and advance.name == "inc", "skip copy")
        pos = second.index(advance)
        need(
            (second[pos - 1].name, second[pos - 1].args) == ("inc", dst) and pos >= 7,
            "skip output increment",
        )
        need(
            code[paths[0][5]].args == f"{advance.args}, [{dst} + 1]", "first duplicate"
        )


def trace(code, site, h, old, previous):
    tag, start = get_guard(code, site, previous)
    top = block(code, start)
    if previous:
        need(
            top[-1] == site and top[0].args.startswith("edx, dword ptr ["),
            "direct insert",
        )
        return (tag.addr, site.addr, site.next)
    zero = top[-1]
    need(
        zero.name == "je"
        and any(
            i.name == "cmp"
            and i.args.startswith("qword ptr [")
            and i.args.endswith("], 0")
            for i in top
        ),
        "empty set",
    )
    empty = block(code, zero.target())
    need(empty[-1] == site, "empty bypass")
    query = block(code, zero.next)
    Q = query[-1]
    need(
        Q.name == "call" and Q.target() == h and query[-2].args.startswith("rdx, "),
        "key lookup",
    )
    key = query[-2].args.split(", ")[1]
    need(contains(empty, "mov", f"edx, dword ptr [{key}]"), "inserted key")
    need(
        any(
            i.name == "lea"
            and i.args.startswith(key + ", [")
            and i.args.endswith(" + 8]")
            or (i.name == "add" and i.args == key + ", 8")
            for i in top
        ),
        "Hit target +8",
    )
    group = block(code, Q.next)
    split = group[-1]
    need(
        split.name == "je" and any(i.name == "pmovmskb" for i in group),
        "candidate mask",
    )
    missing = block(code, split.target())
    branch = missing[-1]
    need(
        branch.name == "jne"
        and any(i.name == "pcmpeqb" and i.args.endswith(", xmm6") for i in missing)
        and any(i.name == "pmovmskb" for i in missing),
        "empty control byte",
    )
    miss = block(code, branch.target())
    need(miss[-1] == site, "miss insert")
    match = block(code, split.next)
    E = match[-1]
    compare = match[-2]
    need(compare.name == "cmp" and compare.args.endswith(" - 4]"), "bucket key")
    reg = compare.args.split(", ")[0]
    need(contains(group + match, "mov", reg + f", dword ptr [{key}]"), "compared key")
    check_arguments(code, old, top, empty, query, group, miss, match, reg)
    if old:
        # 2.0.50 additionally checks whether the matched entry pointer
        # is null. A readable, allocated u32 bucket cannot be null.
        need(E.name == "jne" and E.target() in {i.addr for i in group}, "old mismatch")
        ptr = block(code, E.next)
        need(
            contains(ptr, "cmp", "rax, 4") and ptr[-1].name in ("je", "jne"),
            "old entry pointer",
        )
        b = ptr[-1]
        duplicate = b.target() if b.name == "jne" else b.next
        absent = b.next if b.name == "jne" else b.target()
        need(block(code, absent)[-1] == site, "old absent pointer")
    else:
        need(E.name == "je", "matching key branch")
        duplicate = E.target()
    skipped = block(code, duplicate)
    need(
        skipped[-1].name.startswith("j") and all(i.addr != site.addr for i in skipped),
        "duplicate exclusion",
    )
    return (
        tag.addr,
        zero.addr,
        Q.addr,
        compare.addr,
        E.addr,
        duplicate,
        branch.addr,
        site.addr,
    )


def reject(code, sites, h, old, previous, paths):
    # Flip only in-memory, decoded operations. Assert the intended reason.
    n = 0
    for site, path in zip(sites, paths, strict=True):
        if previous:
            tests = [(path[-1], dict(name="nop"), "no previous insert test")]
        else:
            _, empty, key, cmp_, dup, _, miss, _ = path
            tests = [
                (empty, dict(name="jne"), "empty set"),
                (key, dict(args=site.args), "key lookup"),
                (
                    cmp_,
                    dict(args=code[cmp_].args.replace(" - 4]", " - 8]")),
                    "bucket key",
                ),
                (
                    dup,
                    dict(name="je" if old else "jne"),
                    "old mismatch" if old else "matching key branch",
                ),
                (miss, dict(name="je"), "empty control byte"),
            ]
        for addr, change, reason in tests:
            try:
                trace(
                    code | {addr: replace(code[addr], **change)}, site, h, old, previous
                )
            except ValueError as exc:
                need(str(exc) == reason, "wrong rejection")
                n += 1
            else:
                raise ValueError(f"mutation accepted at {addr:#x}")
    if not (old or previous):
        skip = code[paths[1][5]]
        if skip.name == "mov":
            branch = block(code, skip.addr)[-1]
            for edit, reason in [
                (dict(name="jns"), "Hit skips drop"),
                (dict(args=hex(sites[1].addr)), "skip copy"),
            ]:
                try:
                    phases(
                        code | {branch.addr: replace(branch, **edit)}, paths, sites, old
                    )
                except ValueError as exc:
                    need(str(exc) == reason, "wrong skip rejection")
                    n += 1
                else:
                    raise ValueError("mutation accepted on duplicate path")
    return n


def audit(path, role, seen):
    pinned = role in ORIGINALS
    old = role == "2.0.50"
    previous = role == "previous"
    image = Image(path, ORIGINALS[role][1] if pinned else None)
    need(image.digest not in seen, "duplicate input")
    seen.add(image.digest)
    crate = "graphwarrust" if pinned else "gw2_rebuild"
    parent, chain, code, sites, inner = image.resolve(crate)
    body = next(iter(code))
    h = inner.target()
    paths = [trace(code, i, h, old, previous) for i in sites]
    if not previous:
        phases(code, paths, sites, old)
    if pinned:
        expected = (
            (0xED590, 0x8DB90, 0x6D630, 0x6D651, 0x1415B0)
            if old
            else (0x11D640, 0x11D640, 0xF6980, 0xF69A0, 0x664F0)
        )
        actual = parent, body, sites[0].target(), inner.addr, h
        need(
            image.base == BASE and tuple(i - BASE for i in actual) == expected,
            "archive anchors",
        )
        if old:
            need(chain == [(BASE + 0xEEDA4, body)], "retain edge")
            caller = image.code(parent)
            need(
                caller[BASE + 0xEED97].args == "rcx, [rsp + 0x40]"
                and caller[BASE + 0xEED9C].args == "rdx, [rsp + 0xe0]",
                "Vec and set arguments",
            )
    if role == "inline":
        need(not chain, "expected inline loops")
    count = reject(code, sites, h, old, previous, paths)

    def fmt(seq):
        return " ".join(map(hex, seq))

    print(
        role,
        path.name,
        image.digest[:16],
        "shot",
        hex(parent),
        "edges",
        " ".join(f"{a:#x}->{b:#x}" for a, b in chain) or "inline",
    )
    print(
        "insert, key call in insert, key target",
        fmt([sites[0].target(), inner.addr, h]),
    )
    print(
        "tag insert return_test"
        if previous
        else "tag empty query compare jump duplicate miss insert"
    )
    for path_row in paths:
        print(fmt(path_row))
    print("Rejected", count, "decoded changes")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", help="archived checks always run")
    for key in ("player", "inline", "previous"):
        p.add_argument("--" + key, type=Path, action="append", default=[])
    args = p.parse_args()
    seen = set()
    for version, (manifest, _) in ORIGINALS.items():
        audit(HISTORY / manifest / "graphwarrust.dll", version, seen)
    for key in ("player", "inline", "previous"):
        for path in getattr(args, key):
            audit(path, key, seen)
    if not (args.player or args.inline):
        print("Player comparison NOT RUN")
    if not args.previous:
        print("Previous comparison NOT RUN")


if __name__ == "__main__":
    main()

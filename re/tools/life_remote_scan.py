#!/usr/bin/env python3
"""Inspect the downlink LifeInfo dispatch and queued-death scan. Never load or execute an image."""

import argparse
from hashlib import sha256
from pathlib import Path
from struct import iter_unpack, unpack, unpack_from

from capstone.x86_const import X86_OP_MEM
from addr_probe import Ctx
from linux_history_contracts import CS, relative
from linux_history_names import LINUX, WIN60, check, command, pinned
from obstacle_tick_windows import identity
from player_machine import player_elf_machines, rustc_196
from windows_pe_check import IMAGE_BASE as B, load_dll


class Image:
    def __init__(self, path):
        self.ref = path in (LINUX, WIN60)
        self.win = path.suffix.lower() == ".dll"
        if self.ref:
            pinned(path)
        if self.win:
            pe = load_dll(path, expect_sha=self.ref)
            self.key = identity(pe)
            rows = list(iter_unpack("<III", pe.read(*pe.data_dirs[3])))
            self.sizes = {B + a: b - a for a, b, _ in rows}
            self.unwind = {B + a: r for a, _, r in rows}
            self.read = lambda a, n: pe.read(a - B, n)
            self.rel = {}
        else:
            if not self.ref:
                check(player_elf_machines([path])[path] == 62, "Linux x64")
            elf = Ctx(path)
            self.sizes = dict(elf.fde_ranges)
            self.key = sha256(elf.elf.data).digest()
            self.read = elf.read
            self.rel = elf.rel
            if self.ref:
                check(self.rel[0x9BAC98] == 0x3C2530, "GOT anchor")
        self.r96 = self.win or rustc_196(path)
        if not self.r96:
            check(
                "rustc version 1.99.1 (58cf8f9c3 2026-10-13)"
                in command("readelf", "-p", ".comment", path),
                "rustc producer",
            )
        self.query = None
        if path == LINUX:
            self.remote, self.update = 0x3E2830, 0x454B40
        else:
            symbols = {}
            for line in command("nm", "-C", "--defined-only", path).splitlines():
                row = line.split(None, 2)
                if len(row) == 3 and row[1] in ("t", "T"):
                    symbols.setdefault(row[2], set()).add(int(row[0], 16))

            def find(module, owner, key):
                crate = "graphwarrust" if self.ref else "gw2_rebuild"
                role = f"{crate}::graphwar_{module}::{owner}"
                found = symbols.get(f"{role if self.win else '<' + role + '>'}::{key}", set())
                check(len(found) <= 1, "method ambiguity")
                return next(iter(found), None)

            self.remote = find(
                "remote_event_handler", "GraphwarRemoteEventHandler", "handle_server_remote_event"
            )
            self.update = find("life_manager", "GraphwarLifeManager", "set_alive")
            self.query = find("life_manager", "GraphwarLifeManager", "is_death_queued")
            check(self.remote and self.update, "expected remote and update symbols")
            if self.ref:
                check(
                    (self.remote, self.update, self.query)
                    == (B + 0x19B180, B + 0x11C040, B + 0x11AEE0),
                    "Windows anchor",
                )
        check(self.remote in self.sizes and self.update in self.sizes, "function bounds")

    def ins(self, pc):
        n = self.sizes[pc]
        code = list(CS.disasm(self.read(pc, n), pc))
        check(sum(i.size for i in code) == n, "decode extent")
        return code

    def target(self, i):
        ptr = relative(i)
        return self.rel.get(ptr, ptr)


def dispatch(img, code, tag=27):
    pos = next(k for k, i in enumerate(code) if i.mnemonic == "jmp")
    check([i.mnemonic for i in code[pos - 3 : pos + 1]] == ["lea", "movsxd", "add", "jmp"], "table")
    check(
        any(i.mnemonic == "lea" and i.op_str.endswith(" - 2]") for i in code[: pos - 3]), "tag offset"
    )
    check(
        any(i.mnemonic == "cmp" and i.op_str.endswith(", 0x45") for i in code[: pos - 3]), "tag range"
    )
    base = relative(code[pos - 3])
    return base + unpack("<i", img.read(base + 4 * (tag - 2), 4))[0]


def entry(code, pc):
    return next(k for k, i in enumerate(code) if i.address == pc)


def shape(c):
    """Distinguish load-one-and-branch from slice chunks, including the scalar tail."""
    index = next(k for k, i in enumerate(c) if i.mnemonic == "tzcnt")
    check(
        any(
            sh.mnemonic == "shl"
            and sh.op_str.endswith(", 5")
            and sh.operands[0].reg == c[index].operands[0].reg
            for sh in c[index + 1 : index + 6]
        ),
        "bucket stride",
    )
    k = next(
        k
        for k, i in enumerate(c)
        if k > index
        and i.mnemonic == "cmp"
        and i.operands[0].type == X86_OP_MEM
        and i.operands[0].size == 4
    )
    front = c[index:k]
    check(any(i.mnemonic == "shl" and i.op_str.endswith(", 2") for i in front), "element width")
    check(
        all(
            any(i.mnemonic == "mov" and i.op_str.endswith(f" - {delta}]") for i in front)
            for delta in ("8", "0x10")
        ),
        "vector metadata",
    )
    lanes = [i.disp for i in front if i.mnemonic == "movdqu"]
    if lanes:
        check(
            lanes == [0, 16, 32, 48] and sum(i.mnemonic == "pcmpeqd" for i in front) == 4,
            "16-element comparison",
        )
        return "slice", k
    if c[k + 1].mnemonic == "lea":
        check(
            [i.mnemonic for i in c[k - 2 : k + 3]] == ["cmp", "je", "cmp", "lea", "jne"]
            and c[k + 2].operands[0].imm == c[k - 2].address,
            "iterator comparison",
        )
        return "end-first", k
    check(
        [i.mnemonic for i in c[k : k + 6]] == ["cmp", "je", "add", "cmp", "jne", "jmp"],
        "id-first comparison",
    )
    check(
        c[k + 2].op_str.endswith(", 4") and c[k + 4].operands[0].imm == c[k].address,
        "scalar back edge",
    )
    check(
        c[k].operands[0].mem.index == c[k + 2].operands[0].reg == c[k + 3].operands[1].reg,
        "element index",
    )
    return "id-first", k


def check_call(img, c, start, update):
    def getter(tag):
        first = entry(c, dispatch(img, c, tag))
        return next(k for k in range(first, first + 10) if c[k].mnemonic == "call")

    life = getter(27)
    p = img.target(c[life])
    t = img.target(c[getter(2)])
    check(p == img.target(c[getter(28)]) and p != t, "module getter")
    clock = max(k for k in range(life, update) if c[k].mnemonic == "call")
    check(img.target(c[clock]) == t, "tick getter")
    check(c[update + 1].mnemonic == "inc" and c[update + 1].disp == 16, "life return")
    # The clock value is a u32 payload even when the option tag is zero.
    ticks = [
        i
        for i in c[clock:update]
        if i.mnemonic == "mov"
        and i.disp == 88
        and i.operands[1].type == X86_OP_MEM
        and i.operands[1].size == 4
    ]
    check(len(ticks) == 1, "tick field")
    tick = ticks[0]
    check(tick.op_str.startswith("eax," if img.win else "r8d,"), "tick lane")
    # Follow the clock getter's return register through a possible saved copy.
    reg = tick.operands[1].mem.base
    first = c[clock + 1]
    if first.mnemonic == "mov" and first.op_str.endswith(", rax"):
        check(reg == first.operands[0].reg, "saved tick table")
    else:
        check(tick.reg_name(reg) == "rax", "tick table")
    if img.win:
        check(
            any(
                i.mnemonic == "mov" and i.op_str == "dword ptr [rsp + 0x20], eax"
                for i in c[clock:update]
            ),
            "fifth argument",
        )
    xs = [k for k in range(clock, update) if c[k].mnemonic == "xor" and c[k].op_str.endswith(", 1")]
    check(len(xs) == 1, "optional tick inversion")
    x = xs[0]
    check(
        c[x + 1].mnemonic == "movzx"
        and c[x + 1].operands[1].reg == c[x].operands[0].reg
        and c[x + 1].op_str.startswith("r9d, " if img.win else "ecx, "),
        "optional tick tag",
    )
    loads = [
        i for i in c[start:life] if i.mnemonic in ("mov", "movzx") and i.operands[1].type == X86_OP_MEM
    ]
    check(
        [(i.disp, i.operands[1].size) for i in loads] == [(8, 4), (12, 1)]
        and loads[0].operands[1].mem.base == loads[1].operands[1].mem.base,
        "LifeInfo input",
    )
    if img.ref:
        check(
            (p, t) == ((B + 0x52050, B + 0x534F0) if img.win else (0x46D6A0, 0x46D040)),
            "original getters",
        )
    return life, clock, tick


def describe(img):
    c = img.ins(img.remote)
    start = entry(c, dispatch(img, c))
    (update,) = [j for j, i in enumerate(c) if i.mnemonic == "call" and img.target(i) == img.update]
    life, clock, tick = check_call(img, c, start, update)
    separately = [
        i for i in c[life:clock] if i.mnemonic == "call" and img.query and img.target(i) == img.query
    ]
    if separately:
        check(len(separately) == 1, "single query")
        q = img.ins(img.query)
        form, k = shape(q)
        cmp = q[k]
    else:
        q = c[life:clock]
        form, k = shape(q)
        cmp = q[k]
    return c, start, life, clock, update, tick, cmp, form, bool(separately)


def candidates(path, oracle):
    """Read the minimal Windows COFF object. No linker, no code relocations."""
    obj = path.read_bytes()
    machine, nsect = unpack_from("<HH", obj)
    check(machine == 0x8664 and unpack_from("<H", obj, 16)[0] == 0, "COFF object")
    sections = {}
    for k in range(nsect):
        off = 20 + 40 * k
        name, size, pos, relocs = unpack_from("<8s8xII8xH", obj, off)
        name = name.rstrip(b"\0")
        if name == b".text":
            check(relocs == 0, "text relocations")
        sections[name] = obj[pos : pos + size]
    symbols = {}
    for row in command("nm", "--defined-only", path).splitlines():
        bits = row.split()
        if len(bits) == 3 and bits[1] == "T":
            symbols[int(bits[0], 16)] = bits[2]
    result = {}
    body = sections[b".text"]
    for a, b, xdata in iter_unpack("<III", sections[b".pdata"]):
        raw = body[a:b]
        code = list(CS.disasm(raw, a))
        check(sum(i.size for i in code) == b - a == len(raw), "COFF extent")
        if raw == oracle:
            check(
                sections[b".xdata"][xdata : xdata + 8] == bytes.fromhex("0101010001600000"),
                "COFF unwind",
            )
        result[symbols[a]] = (b - a, shape(code)[0], raw == oracle)
    check(
        result
        == {
            "via_loops": (188, "id-first", True),
            "via_pairs": (188, "id-first", True),
            "via_slice": (298, "slice", False),
            "via_iter": (177, "end-first", False),
        },
        "Windows forms",
    )
    print("Win64 forms (bytes, comparison, complete body equal):", result)


def inline_edges(img, c, start, life, clock, update, cmp):
    """Both originals finish the hit arm before looking up a clock."""
    pos = entry(c, cmp.address)
    inputs = [
        i.op_str.split(",")[0]
        for i in c[start:life]
        if i.mnemonic in ("mov", "movzx") and i.operands[1].type == X86_OP_MEM
    ]
    key, flag = inputs
    check(cmp.op_str.endswith(", " + key), "scan ID")
    end = [f"{i.mnemonic} {i.op_str}" for i in c[clock:update]]
    check(("mov edx, " if img.win else "mov esi, ") + key in end, "forward ID")
    if img.win:
        check("mov r8d, " + flag in end, "forward flag")
        x = next(k for k, i in enumerate(c[clock:update]) if i.mnemonic == "xor")
        check(
            end[x - 1] in ("mov ecx, " + flag, "mov edx, " + flag)
            and end[x] == ("xor cl, 1" if end[x - 1].startswith("mov ecx") else "xor dl, 1"),
            "flag to tag",
        )
    else:
        check(
            flag == "r14d"
            and "movzx edx, r14b" in end
            and "xor r14b, 1" in end
            and end.index("movzx edx, r14b") < end.index("xor r14b, 1"),
            "forward flag and tag",
        )
    after = pos + 1
    check(c[after].mnemonic == "je", "hit branch")
    hit = entry(c, c[after].operands[0].imm)
    release = c[clock - 1]
    check(
        release.mnemonic == "mov" and release.disp == 16 and c[hit].bytes == release.bytes,
        "shared return",
    )
    check(
        sum(i.mnemonic == "je" and i.operands[0].imm == release.address for i in c[life:pos]) == 2,
        "empty and exhausted buckets",
    )
    done = entry(c, c[hit + 1].operands[0].imm)
    check(
        c[hit + 1].mnemonic == "jmp"
        and done > update
        and c[done].mnemonic == "dec"
        and not c[done].disp,
        "skip update",
    )
    check(
        c[pos + 5].operands[0].imm
        == next(c[j] for j in range(pos - 1, life, -1) if c[j].mnemonic == "je").operands[0].imm,
        "empty vector",
    )
    return c[hit].address


def reject(fn, reason):
    try:
        fn()
    except ValueError as e:
        if str(e) == reason:
            return
        raise
    raise AssertionError("accepted: " + reason)


def controls(img, c, start, life, clock, update, tick, cmp):
    def changed(i, offset):
        raw = bytearray(i.bytes)
        raw[offset] ^= 1
        out = c.copy()
        out[entry(c, i.address)] = next(CS.disasm(bytes(raw), i.address))
        return out

    pos = entry(c, cmp.address)
    reject(
        lambda: shape(changed(c[pos + 1], -c[pos + 1].imm_size - 1)[life:clock]),
        "id-first comparison",
    )
    reject(lambda: shape(changed(c[pos + 2], -1)[life:clock]), "scalar back edge")
    reject(lambda: check_call(img, changed(tick, tick.disp_offset), start, update), "tick field")
    tag = next(i for i in c[clock:update] if i.mnemonic == "xor")
    reject(lambda: check_call(img, changed(tag, -1), start, update), "optional tick inversion")


def inspect(path, mode, seen, negative=False):
    img = Image(path)
    check(img.key not in seen, "duplicate image")
    seen.add(img.key)
    c, start, life, clock, update, tick, cmp, form, sep = describe(img)
    if not sep and form == "id-first":
        hit = inline_edges(img, c, start, life, clock, update, cmp)
    if img.ref:
        check(not sep and form == "id-first", "original comparison")
        if negative:
            controls(img, c, start, life, clock, update, tick, cmp)
        check(
            (c[start].address, cmp.address, hit, c[clock].address, tick.address, c[update].address)
            == (
                (B + 0x19C14A, B + 0x19C210, B + 0x19CADE, B + 0x19CB66, B + 0x19CB97, B + 0x19CBB9)
                if img.win
                else (0x3E38DD, 0x3E39A0, 0x3E435E, 0x3E43E3, 0x3E4415, 0x3E4435)
            ),
            "anchor",
        )
    elif mode == "before":
        check(sep and form == "slice", "slice baseline")
    elif mode == "player":
        check(not sep and form == "id-first", "expected inline short circuit")
    else:
        check(not sep and form == ("end-first" if img.r96 else "id-first"), "iterator baseline")
    print(
        mode,
        "windows96" if img.win else "linux96" if img.r96 else "linux99",
        path.name,
        "callee" if sep else "inline",
        form,
        "start/scan/clock/tick/update",
        *(hex(i.address) for i in (c[start], cmp, c[clock], tick, c[update])),
    )
    if img.win and img.query:
        qc = img.ins(img.query)
        print("Win standalone", hex(img.query), img.sizes[img.query], shape(qc)[0])
        unw = img.read(B + img.unwind[img.query], 8)
        if img.ref or mode == "player":
            check(unw == bytes.fromhex("0101010001600000"), "standalone unwind")
        return img.read(img.query, img.sizes[img.query])


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    ap.add_argument("--forms", type=Path, help="MinGW Rust 1.96 COFF object")
    modes = ["before", "player", "iterator"]
    for mode in modes:
        ap.add_argument("--" + mode, action="append", type=Path, default=[])
    args = ap.parse_args()
    seen = set()
    for path in (LINUX, WIN60):
        original = inspect(path, "original", seen, args.negative)
    check(len(original) == 188, "standalone extent")
    if args.negative:
        print("Rejected branch, step, clock displacement and inversion changes on both originals.")
    if args.forms:
        candidates(args.forms, original)
    else:
        print("COFF forms NOT RUN")
    if not any(getattr(args, m) for m in modes):
        print("Player comparison NOT RUN")
    for mode in modes:
        for path in getattr(args, mode):
            other = inspect(path, mode, seen)
            if path.suffix.lower() == ".dll":
                check(bool(other) and (other == original) == (mode == "player"), "standalone bytes")


if __name__ == "__main__":
    main()

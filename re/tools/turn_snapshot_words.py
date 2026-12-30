#!/usr/bin/env python3
"""Observe raw turn fields while the AI clones its input under the source mutex.

Use guest memory only. The second word with tag zero is a marker, not a Rust value.
The optional instruction-boundary replacement is not a legal concurrent mutation.
"""

from argparse import ArgumentParser
from itertools import product
from pathlib import Path
from struct import pack, unpack

import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_X8
from unicorn.x86_const import UC_X86_REG_RIP

from entity_setup_platforms import buckets
from evolutionator_oracle import AndroidEvolutionator
from linux_history_names import LINUX, WIN24, WIN60, check, pinned
from linux_oracle import LinuxOracle
from macos_history import load
from macos_machine import STACK, MachMachine, mac_imports
from manager_callbacks import seed_map
from player_machine import Machine, player_elf_machines
from turn_lists import vector
from windows_machine import WindowsMachine
from windows_pe_check import PE

OWNER = ("graphwar_function_evolutionator", "GraphwarFunctionEvolutionator")
SITES = {
    "Windows-2024": (0x1801A462B, 0x1801A462F),
    "Windows-2.0.60": (0x18013B6E4, 0x18013B715),
    "Linux": (0x51F205, 0x51F23C),
    "Android": (0x4155E8, 0x4155F0),
    "2.0.53-x86_64": (0x167200, 0x167243),
    "2.0.54-x86_64": (0xC61A0, 0xC61E3),
    "2.0.57-x86_64": (0x9A862, 0x9A867, 0x9A86B),
    "2.0.60-x86_64": (0xB7812, 0xB7817, 0xB781B),
    "2.0.53-arm64": (0x6C71C, 0x6C744),
    "2.0.54-arm64": (0x15BB60, 0x15BB88),
    "2.0.57-arm64": (0x88340, 0x88344, 0x88344),
    "2.0.60-arm64": (0xD5160, 0xD5164, 0xD5164),
}
# Each store is simulated between instructions, never between accesses of one LDP.
OTHER = 0xA1B2C3D4


class Windows(WindowsMachine):
    def __init__(self, path):
        pinned(path)
        self.path = path
        super().__init__()
        self.memory_imports()

    def specimen(self):
        return PE(self.path)

    def allocator_site(self, symbol):
        if self.path == WIN24:
            [pc] = [p for p, names in self.text.items() if "__rust_" + symbol in names]
            return pc
        return super().allocator_site(symbol)


def images(wide, split):
    for path, label, rva in (
        (WIN24, "Windows-2024", 0x1A3D50),
        (WIN60, "Windows-2.0.60", 0x13B0F0),
    ):
        m = Windows(path)
        yield label, m, m.method(OWNER, "new", rva), "wide"
    yield "Linux", Machine(LINUX, reference=True), 0x51EB90, "wide"
    yield "Android", AndroidEvolutionator(), 0x415158, "wide"
    for v, variants in load()[0].items():
        for arch, image in variants.items():
            m = MachMachine(image, lse=True)
            m.locks = {}
            mac_imports(m, mutexes=m.locks)
            addr = image.one("<graphwarrust::" + "::".join(OWNER) + ">::new")
            style = (
                ("pair" if m.arm else "split") if v in ("2.0.57", "2.0.60") else "wide"
            )
            yield v + "-" + arch, m, addr, style
    for path in wide + split:
        m = Machine(path)
        [addr] = [
            p
            for p, s in m.symbols
            if s
            in {
                "gw2_rebuild::" + "::".join(OWNER) + "::new",
                "<gw2_rebuild::" + "::".join(OWNER) + ">::new",
            }
        ]
        yield str(path), m, addr, "split" if path in split else "wide"


def invoke(m, ctor, out, plane, sources):
    args = (*sources, 0, 3, 0)
    if isinstance(m, Windows):
        m.wr(m.SP + 40, pack("<6Q", *args[2:]))
        check(m.invoke(ctor, out, plane, *args[:2])[0] == out, "PE sret")
    elif isinstance(m, AndroidEvolutionator):
        check(ctor == 0x415158, "Android entry")
        m.obj = out
        m.construct(plane, *args)
    elif isinstance(m, MachMachine):
        if m.arm:
            m.uc.reg_write(UC_ARM64_REG_X8, out)
            m.wq(STACK, 0)
            m.invoke(ctor, plane, *args[:-1])
        else:
            m.wr(STACK, pack("<4Q", *args[4:]))
            check(m.invoke(ctor, out, plane, *args[:4]) == out, "Mach sret")
    else:
        m.wr(m.STACK_BASE + m.STACK_SIZE - 0x2000, pack("<4Q", *args[4:]))
        check(m.invoke(ctor, out, plane, *args[:4]) == out, "Linux sret")


def shape(m, arm, trace, style, expected):
    fields = [(off, n) for _, off, n in trace]
    check(
        fields == [(88, 1)] + ([(32, 8)] if style == "wide" else [(32, 4), (36, 4)]),
        trace,
    )
    pcs = tuple(p for p, _, _ in trace)
    check(expected is None or pcs == expected, (pcs, expected))
    dec = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        if arm
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    op = next(dec.disasm(m.rd(pcs[1], 16), pcs[1]))
    check(pcs[0] < pcs[1], trace)
    after = op.address + op.size
    if style == "pair":
        check(
            arm
            and pcs[2] == pcs[1]
            and op.mnemonic == "ldp"
            and op.op_str.startswith("w"),
            op,
        )
    elif style == "split":
        check(not arm and pcs[2] == after and op.mnemonic == "mov", op)
    else:
        check(style == "wide" and op.mnemonic in ("mov", "movsd", "ldr"), op)
    return pcs, after


def snapshot(linux, m, ctor, mode, flag, word, count, after=None):
    mac = isinstance(m, MachMachine)
    arm = m.arm if mac else isinstance(m, AndroidEvolutionator)
    prefix = 32 if mac else 24

    def arc(data):
        p = m.alloc(prefix + len(data))
        m.wr(p, pack("<QQ", 8, 1) + bytes(prefix - 16) + data)
        return p

    ctrl = m.alloc(32)
    m.wr(ctrl, b"\xff" * 32)
    empty = pack("<6Q", ctrl, 0, 0, 0, 11, 22)
    out, plane = m.alloc(96), m.alloc(24)
    m.wr(plane, pack("<3Q", 0, 1, 0))
    ids = list(range(17, 17 + count))
    turn = arc(
        vector(m, ids)
        + pack("<QII", max(count - 1, 0), flag, word)
        + empty
        + pack("<Q", mode)
    )
    base = turn + prefix
    if count:
        rows = {
            k: pack("<II", k, 0) + vector(m, [k + 100, k + 200]) + pack("<Q", k & 1)
            for k in ids
        }
        seed_map(linux, m, base + 40, 40, rows)
    sources = (arc(empty), arc(empty * 2), turn, arc(empty), arc(empty))

    def locked():
        if mac:
            return m.locks[m.rq(turn + 16)]
        return m.rd(turn + 16, 4) == pack("<I", 1)

    reads = []

    def observe(uc, op, q, n, v, _):
        check(op == UC_MEM_READ and locked(), "unlocked turn data or write")
        pc = uc.reg_read(UC_ARM64_REG_PC if arm else UC_X86_REG_RIP)
        reads.append((pc, q - base, n))

    changed = []

    def change(uc, pc, *_):
        check(locked(), "replacement outside lock")
        m.wr(base + 32, pack("<II", 1 - flag, OTHER))
        changed.append(pc)

    hooks = [
        m.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, observe, begin=base, end=base + 95
        )
    ]
    if after:
        hooks.append(m.uc.hook_add(UC_HOOK_CODE, change, begin=after, end=after))
        m.uc.ctl_flush_tb()
    try:
        invoke(m, ctor, out, plane, sources)
    finally:
        for h in hooks:
            m.uc.hook_del(h)
    check(changed == ([after] if after else []), changed)
    expected_source = (1 - flag, OTHER) if after else (flag, word)
    check(unpack("<II", m.rd(base + 32, 8)) == expected_source, "source mutation")
    check(not locked() and all(m.rq(s) == 7 for s in sources), "original references")
    dst = m.rq(out + 56)
    check(dst not in sources and m.rq(dst) == 1, "turn snapshot")
    data = dst + prefix
    check(m.rd(data + 88, 1) == bytes([mode]), "turn mode")
    check(
        m.rd(data + 16, 16)
        == m.rd(base + 16, 16)
        == pack("<2Q", count, max(count - 1, 0)),
        "turn cursor",
    )
    if count:
        a, b = buckets(m, base + 40, 40), buckets(m, data + 40, 40)
        check(
            a.keys() == b.keys() == set(ids) and m.rq(base + 40) != m.rq(data + 40),
            "roster",
        )
        for k in ids:
            check(
                m.rq(a[k] + 32) == m.rq(b[k] + 32) == k & 1,
                "soldier cursor",
            )
        buffers = set()
        for x, y, values in [(base, data, ids)] + [
            (a[k] + 8, b[k] + 8, [k + 100, k + 200]) for k in ids
        ]:
            u, v = m.rq(x + 8), m.rq(y + 8)
            check(
                u != v and u not in buffers and v not in buffers,
                "shared roster buffer",
            )
            buffers.update((u, v))
            check(
                m.rq(x + 16) == m.rq(y + 16) == len(values)
                and m.rd(u, 4 * len(values))
                == m.rd(v, 4 * len(values))
                == pack(f"<{len(values)}I", *values),
                "cloned vector",
            )
    else:
        check(m.rq(data + 64) == 0, "empty roster")
    check(
        any(o == 48 for _, o, _ in reads) and reads[-1][1] in (32, 36),
        "table to scalar",
    )
    scalar = [
        (pc, o, n)
        for pc, o, n in reads
        if (o < 40 and o + n > 32) or (o <= 88 and o + n > 88)
    ]
    check(reads[-len(scalar) :] == scalar, "extra source fields after deadline")
    return arm, scalar, unpack("<II", m.rd(data + 32, 8))


def verify_copy(copy, flag, word, style, after):
    check(copy == (flag, OTHER if after and style == "split" else word), copy)


def negatives(m, arm, trace, style, expected):
    other = "split" if style != "split" else "pair"
    for trial in (
        lambda: shape(m, arm, trace[::-1], style, expected),
        lambda: shape(m, arm, trace[:-1], style, expected),
        lambda: shape(m, arm, trace, style, tuple(pc + 1 for pc in expected)),
        lambda: shape(m, arm, trace, other, expected),
        lambda: verify_copy((0, 0), 0, OTHER, style, False),
        lambda: verify_copy((1, 13 if style == "split" else OTHER), 1, 13, style, True),
    ):
        try:
            trial()
        except ValueError:
            continue
        raise ValueError("accepted a changed observation")


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    for s in ("wide", "split"):
        parser.add_argument(
            "--" + s + "-player", type=Path, action="append", default=[]
        )
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    groups = args.wide_player, args.split_player
    check(
        all(t == 62 for t in player_elf_machines(*groups).values()), "Linux x86-64 only"
    )
    linux = LinuxOracle()
    seen = set()
    for label, m, ctor, style in images(*groups):
        check(label not in seen, label)
        seen.add(label)
        expected = SITES.get(label)
        for mode, flag, value, count in product(
            (0, 1), (0, 1), (0, 1, 0xFFFFFFFF, OTHER), (0, 2)
        ):
            arm, trace, copy = snapshot(linux, m, ctor, mode, flag, value, count)
            expected, after = shape(m, arm, trace, style, expected)
            verify_copy(copy, flag, value, style, False)
        for flag in (0, 1):
            arm, trace, copy = snapshot(linux, m, ctor, 1, flag, 13, 2, after)
            check(
                shape(m, arm, trace, style, expected) == (expected, after),
                "replacement path",
            )
            verify_copy(copy, flag, 13, style, True)
        if args.negative:
            negatives(m, arm, trace, style, expected)
        print(label, style, *(hex(a) for a in expected), "32 copies, 2 interventions")
    check(SITES.keys() <= seen, "missing reference")
    if args.negative:
        print("Changed observations rejected:", 6 * len(seen))
    if not any(groups):
        print("Linux players not requested; skipped")


if __name__ == "__main__":
    main()

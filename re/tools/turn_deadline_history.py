#!/usr/bin/env python3
"""Historical Linux deadline checks. Use only pinned samples and synthetic storage.

This probes the original byte-level stores, not Rust validity of inactive words.
The old direct receiver slice begins after event dispatch. TLS, allocation,
weak lookup and the add_event boundary are modeled. No live game is started.
"""

from argparse import ArgumentParser
from pathlib import Path
from dataclasses import dataclass
from itertools import product
import re
from struct import pack, unpack

from capstone import CS_OP_IMM
from linux_history_contracts import (
    AX,
    CS,
    DI,
    DX,
    IP,
    PTR,
    SP,
    STACK,
    Guest,
    code,
    normalized,
    relative,
    word,
)
from linux_history_names import LINUX, MIDDLE, OLD, check, command, elf
from turn_type_history import KEYS, names
from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MEM_READ,
    UC_MEM_WRITE,
)
from unicorn.x86_const import (
    UC_X86_REG_R14 as R14,
    UC_X86_REG_R8 as R8,
    UC_X86_REG_RBX as BX,
)


@dataclass(frozen=True)
class Sites:
    ctor: int
    cyclic: int
    alloc: int
    keys: int
    getter: int
    setter: int
    server: int
    panel: int
    receive: int
    event: int
    lookup: int
    add: int


SITES = {
    OLD: Sites(
        0x1DC670,
        0x201E30,
        0x229170,
        0x8A100,
        0x1DEC00,
        0x1DE5A0,
        0x1A7BA0,
        0x11FB10,
        0x19E5F0,
        0x19F558,
        0x1D5700,
        0x101640,
    ),
    MIDDLE: Sites(
        0x44D200,
        0x444990,
        0x51EC90,
        0x463450,
        0x44C930,
        0x44CBE0,
        0x458380,
        0x4BA720,
        0x4C0210,
        0x4C0F38,
        0x455C80,
        0x4B1870,
    ),
    LINUX: Sites(
        0x463790,
        0x5242F0,
        0x528060,
        0x47B5B0,
        0x462EC0,
        0x463170,
        0x470840,
        0x3DCBB0,
        0x3E2830,
        0x3E3558,
        0x46CE20,
        0x3D3530,
    ),
}
RC = PTR
ARC = PTR + 256
QUEUE = PTR + 512
KEYS_PTR = PTR + 768
INCOMING = PTR + 1024
WEAK = PTR + 1280
EXCLUSIVE = (1 << 64) - 1
LOW = (1 << 32) - 1
TAG = (1 << 63) + 49


def sizes(path):
    return {
        int(a, 16): int(b, 16) - int(a, 16)
        for a, b in re.findall(
            r"pc=([0-9a-f]+)\.\.([0-9a-f]+)", command("readelf", "-wf", path)
        )
    }


def target(g, i):
    addr = relative(i)
    if addr is None or i.operands[0].type == CS_OP_IMM:
        return addr
    return g.readq(addr)


def inspect(path, g, p, fs):
    if path == OLD:
        syms = elf(OLD)
        names("Linux 2.0.50", [x.name for x in syms], 30)
        for key, addr in zip(
            KEYS, (p.getter, p.server, p.panel, p.setter, p.receive), strict=True
        ):
            name = "graphwarrust::" + "::".join(key)
            [row] = [x for x in syms if x.kind == "FUNC" and x.name == name]
            check((row.addr, row.size) == (addr, fs[addr]), (key, row, fs[addr]))
        check(".debug_info" not in command("readelf", "-SW", OLD), "review DWARF")
        check(
            not any("core::option::Option<u32>" in x.name for x in syms),
            "review generics",
        )
    elif path == LINUX:
        check(g.readq(0x9BAC98) == 0x3C2530, "known GOT edge")

    def body(pc):
        return code(g.image, pc, fs[pc])

    def edge(pc, dest):
        ins = body(pc)
        [at] = [
            idx
            for idx, i in enumerate(ins)
            if i.mnemonic == "call" and target(g, i) == dest
        ]
        return ins, at

    tests = []
    branches = []
    for pc in (p.server, p.panel):
        ins, i = edge(pc, p.getter)
        op = ins[i + 2]
        expected = (
            ("cmp", "eax, 1") if pc == p.server or path == OLD else ("test", "al, 1")
        )
        check((op.mnemonic, op.op_str) == expected, (op.address, expected))
        branch = next(k for k in ins[i + 3 : i + 6] if k.mnemonic in ("je", "jne"))
        check(
            branch.mnemonic == ("jne" if pc == p.server or path == OLD else "je"),
            "test branch",
        )
        branches.append(
            (ins[i].address, branch.address + branch.size, branch.operands[0].imm)
        )
        tests.append(f"{ins[i].address:#x}/{op.address:#x} {op.mnemonic} {op.op_str}")
    ins, i = edge(p.receive, p.setter)
    start = [n for n, item in enumerate(ins) if item.address == p.event]
    check(len(start) == 1 and start[0] < i, "typed dispatch")
    seen = [(item.mnemonic, item.op_str) for item in ins[i - 2 : i]]
    check(seen == [("mov", "esi, r14d"), ("mov", "edx, ebp")], seen)
    check(
        ins[i + 1].mnemonic == "inc" and ins[i + 1].op_str == "qword ptr [r15 + 0x10]",
        "release",
    )
    edge(p.setter, p.add)
    edge(p.ctor, p.cyclic)
    print(path.parent.name, *tests, f"setter {ins[i].address:#x}->{p.setter:#x}")
    return ins[i + 2].address, branches


def construct(path, g, p, marker, delta=0):
    old = path == OLD
    u = g.u
    u.mem_write(STACK - 512, b"\xa5" * 512)
    source = STACK - 0xD8 + (0x84 if old else 0x94)
    u.mem_write(source + delta, pack("<I", marker))
    u.mem_write(KEYS_PTR, (word(1) if old else b"") + word(12345) + word(45678))
    u.mem_write(ARC, b"\x5c" * 120)
    u.mem_write(RC, b"\xf3" * 56)
    calls = []

    def alloc(length, align, *_):
        calls.append((length, align))
        return {56: RC, 120: ARC}[length]

    def keys(*_):
        calls.append("keys")
        return KEYS_PTR

    g.hooks = {p.alloc: alloc, p.keys: keys}
    if not old:
        g.hooks[0x51ECD0 if path == MIDDLE else 0x5280A0] = lambda *_: 0
    accesses = []

    def observe(uc, kind, addr, width, value, _):
        if addr <= source and addr + width >= source + 4:
            accesses.append((kind, uc.reg_read(IP)))

    hook = u.hook_add(UC_HOOK_MEM_WRITE | UC_HOOK_MEM_READ, observe)
    try:
        g.run(p.cyclic, QUEUE, WEAK)
    finally:
        u.hook_del(hook)
    check(calls == [(56, 8)] + ["keys"] * (3 if old else 1) + [(120, 8)], calls)
    check(accesses == [(UC_MEM_READ, p.cyclic + (0x11D if old else 0xC8))], accesses)
    check(g.readq(KEYS_PTR + (8 if old else 0)) == 12346, "hash state")
    check(u.reg_read(AX) == RC and g.readq(RC + 48) == ARC, "Rc fields")
    check((g.readq(RC + 32), g.readq(RC + 40)) == (QUEUE, WEAK), "queue/container")
    check(
        g.readq(ARC + 56) == (0xA5A5A5A5 if delta else marker) << 32,
        "inactive storage changed",
    )


def consume(path, g, sites, flag, payload):
    """Execute from each actual getter call up to the split, never past it."""
    u = g.u
    g.hooks = {}
    for n, (site, fall, jump) in enumerate(sites):
        stops = (fall, jump)

        def stop(uc, pc, size, _):
            if pc in stops:
                uc.emu_stop()

        h = u.hook_add(UC_HOOK_CODE, stop)
        try:
            u.mem_write(RC + 16, word(1))
            u.reg_write(SP, STACK - 0x308)
            u.reg_write(DI, RC + 24)
            u.reg_write(BX if path == OLD and n else R14, RC)
            u.emu_start(site, 0, count=200)
            check(
                (u.reg_read(AX) & LOW, u.reg_read(DX) & LOW) == (flag, payload),
                "pre-branch register pair",
            )
            check(u.reg_read(IP) == (fall if flag else jump), "timer branch")
            check(g.readq(RC + 16) == 0, "getter borrow")
            check(g.readq(ARC + 16) & LOW == 0, "timer lock")
        finally:
            u.hook_del(h)


def receive(path, g, p, end, branches):
    u = g.u
    events = []
    accesses = []

    def lookup(obj, *_):
        check(obj == WEAK, "weak input")
        events.append("lookup")
        return RC

    def publish(queue, event, *_):
        check(queue == QUEUE + 24 and g.readq(QUEUE + 16) == EXCLUSIVE, "queue borrow")
        check(
            g.readq(RC + 16) == EXCLUSIVE and g.readq(ARC + 16) & LOW == 1,
            "receiver borrow",
        )
        events.append(unpack("<QIB", u.mem_read(event, 13)))

    g.hooks = {p.lookup: lookup, p.add: publish}
    u.mem_write(QUEUE, word(2) + word(1) + word(0))

    def access(uc, kind, addr, size, v, _):
        accesses.append((kind, addr - ARC, size, uc.reg_read(IP)))

    h = u.hook_add(
        UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access, begin=ARC + 56, end=ARC + 63
    )
    old = path == OLD
    runs = 0
    try:
        for mode, tick in product(range(6), (0, 1, LOW)):
            events.clear()
            accesses.clear()
            u.mem_write(INCOMING, pack("<QIB", TAG, tick, mode))
            u.reg_write(SP, STACK - 0x108)
            u.reg_write(DX, WEAK)
            u.reg_write(R8 if old else BX, INCOMING)
            u.emu_start(p.event, end, count=240)
            check(u.reg_read(IP) == end, "receive stopped early")
            on = mode != 5
            expected = ["lookup", (TAG, tick if on else 0, 1 if on else 5)]
            check(events == expected, (events, expected))
            check(g.readq(ARC + 56) == (int(on) | (tick << 32)), "input words")
            check(
                [g.readq(RC + 16), g.readq(ARC + 16) & LOW, g.readq(QUEUE + 16)]
                == [0, 0, 0],
                "release",
            )
            mark = [
                (UC_MEM_WRITE, 56, 4, p.setter + 0x4E),
                (UC_MEM_WRITE, 60, 4, p.setter + 0x52),
                (UC_MEM_READ, 56, 4 if old else 1, p.setter + (0x88 if old else 0x8E)),
            ]
            if on:
                mark.append((UC_MEM_READ, 60, 4, p.setter + (0x8F if old else 0x95)))
            check(accesses == mark, (accesses, mark))
            accesses.clear()
            g.run(p.getter, RC + 24)
            check(
                (u.reg_read(AX) & LOW, u.reg_read(DX) & LOW) == (int(on), tick),
                "registers",
            )
            check(
                [r[:3] for r in accesses]
                == [(UC_MEM_READ, 56, 4), (UC_MEM_READ, 60, 4)],
                accesses,
            )
            u.hook_del(h)
            h = None
            consume(path, g, branches, int(on), tick)
            g.hooks = {p.lookup: lookup, p.add: publish}
            h = u.hook_add(
                UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
                access,
                begin=ARC + 56,
                end=ARC + 63,
            )
            runs += 1
    finally:
        if h is not None:
            u.hook_del(h)
    return runs


def check_player(path, reference):
    """Require the four 1.96-v0 instruction shapes including the cyclic copy."""
    import turn_timer_init as init
    from player_machine import Machine, rustc_196

    check(rustc_196(path), "player comparison requires the 1.96.0 build")
    m = Machine(path)
    f = sizes(path)
    [cyclic] = [
        p
        for p, n in m.symbols
        if "::new_cyclic_in" in n
        and "::graphwar_turn_manager::GraphwarTurnManager" in n
    ]

    def method(name):
        return m.pick("::GraphwarTurnManager>::" + name)

    pcs = [
        method("new"),
        cyclic,
        method("get_end_of_turn_tick"),
        method("set_end_of_turn_tick"),
    ]
    for pc, expected in zip(pcs, reference[:4], strict=True):
        instructions = list(CS.disasm(m.rd(pc, f[pc]), pc))
        check(sum(i.size for i in instructions) == f[pc], "incomplete comparison")
        check(
            normalized(instructions) == expected,
            ("normalized player mismatch", hex(pc)),
        )
        if pc == pcs[0]:
            first = next(i for i in instructions if i.mnemonic == "call")
            check(relative(first) == cyclic, "outer constructor")
        if pc == pcs[-1]:
            first = next(i for i in instructions if i.mnemonic == "call")
            check(
                first.disp_size == 4
                and m.rq(relative(first)) == m.pick("::GraphwarEventQueue>::add_event"),
                "queue target",
            )
    # Reuse the stack-marker experiment without overriding a pinned row.
    label = "deadline-player"
    check(label not in init.SITES and label not in init.STEPS, "unexpected test name")
    _, orig, *frame = init.SITES["linux"]
    init.SITES[label] = (pcs[0], cyclic, *frame)
    init.STEPS[label] = tuple(cyclic + i - orig for i in init.STEPS["linux"])
    try:
        for marker in (0, 1, 0xA1B2C3D4, LOW):
            init.check_one(label, m, marker)
        for delta in (-4, 4):
            init.check_one(label, m, 0xA1B2C3D4, delta)
    finally:
        del init.SITES[label]
        del init.STEPS[label]
    print(
        "4 normalized player bodies",
        *(hex(p) for p in pcs),
        "4 markers + 2 adjacent controls",
    )


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--typed-player",
        action="append",
        type=Path,
        default=[],
        help="Linux 1.96.0 v0 player with a typed turn deadline",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    blocks = []
    for path, p in SITES.items():
        g = Guest(path)
        fs = sizes(path)
        end, branches = inspect(path, g, p, fs)
        for m in (0, 1, 0xA1B2C3D4, LOW):
            construct(path, g, p, m)
            consume(path, g, branches, 0, m)
        for delta in (-4, 4):
            construct(path, g, p, 0xA1B2C3D4, delta)
        print(
            path.parent.name,
            "4 markers + 2 adjacent controls,",
            receive(path, g, p, end, branches),
            "typed inputs, 44 caller branches",
        )
        if path != OLD:
            blocks.append(
                [
                    normalized(code(g.image, addr, fs[addr]))
                    for addr in (p.ctor, p.cyclic, p.getter, p.setter, p.server)
                ]
            )
    check(blocks[0] == blocks[1], "normalized Linux methods diverged")
    print("2.0.54 vs 2.0.60 normalized lengths", [len(s) for s in blocks[0]])
    if args.typed_player:
        from player_machine import player_elf_machines

        check(
            set(player_elf_machines(args.typed_player).values()) == {62},
            "expected distinct Linux x86_64 builds",
        )
        for path in args.typed_player:
            check_player(path, blocks[1])
    else:
        print("SKIP typed player comparison")


if __name__ == "__main__":
    main()

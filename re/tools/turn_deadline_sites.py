#!/usr/bin/env python3
"""Match the shared turn timer getter and the post-turn return-to-setup guard.

Read the get_end_of_turn_tick, handle_tick and play panel call sites. Run the
getter on controlled pairs, including noncanonical discriminants. In a
separate test call handle_tick in EndingGame with empty callbacks and one
preallocated queue slot. No guest connection, art or real clock is needed.
"""

import argparse
import gc
import subprocess
from itertools import product
from pathlib import Path
from struct import pack

import capstone as cs
from crossarch_emu import A64
from linux_oracle import LinuxOracle
from linux_oracle import _require as check
from macos_machine import mac_imports
from macos_module_check import Modules
from macos_symbols import images
from module_container_oracle import AndroidOracle
from player_machine import Machine, player_elf_machines
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import arm64_const as arm
from unicorn import x86_const as x86
from windows_machine import WindowsMachine

if not __debug__:
    raise SystemExit("turn_deadline_sites needs assertion checks")
HIGH = 1 << 63
MASK = 0xFFFFFFFF
KEYS = [
    ("graphwar_turn_manager", "GraphwarTurnManager", "get_end_of_turn_tick"),
    ("graphwar_game_state_manager", "GraphwarGameStateManager", "handle_tick"),
    ("graphwar_play_screen_control", "GraphwarPlayScreenControl", "process"),
]


def originals():
    m = LinuxOracle()
    check(m.rq(0x9BAC98) == 0x3C2530, "control GOT")
    yield "linux", m, False, [(0x462EC0, 0x111), (0x470840, 0x32D), (0x3DCBB0, 0x2242)]
    m = AndroidOracle()
    nm = subprocess.check_output(["nm", "-S", "-C", "--defined-only", m.so], text=True)
    sites = []
    for key in KEYS:
        [r] = [r for r in nm.splitlines() if r.endswith("::".join(("graphwarrust", *key)))]
        sites.append(tuple(int(i, 16) for i in r.split()[:2]))
    yield "android", m, True, sites
    m = WindowsMachine()
    pcs = [
        m.method((a, b), c, d)
        for (a, b, c), d in zip(KEYS, [0x4AAD0, 0x55EA0, 0x1954E0], strict=True)
    ]
    yield "windows", m, False, [(p, min(a for a in m.text if a > p) - p) for p in pcs]
    for image in images().values():
        m = Modules(image, lse=True)
        mac_imports(m, mutexes={})
        pcs = [image.one(f"<graphwarrust::{a}::{b}>::{c}") for a, b, c in KEYS]
        yield "mac-" + image.arch, m, image.arch == "arm64", [(p, len(image.span(p))) for p in pcs]


def player_scope(m):
    from legacy_manager_sites import legacy_manager

    return "::" if legacy_manager(m, "graphwar_turn_manager::GraphwarTurnManager") else ">::"


def deadline_entry(m):
    """Look up one shared player entry, including previous builds for controls."""
    scope = player_scope(m)
    methods = ("get_end_of_turn_tick", "deadline_words")
    patterns = {
        sep: tuple(f"::GraphwarTurnManager{sep}{f}" for f in methods)
        for sep in (">::", "::")
    }
    hits = {
        (addr, sep)
        for addr, name in m.symbols
        for sep, choices in patterns.items()
        if name.endswith(choices)
    }
    check({s for _, s in hits} == {scope}, ("getter symbol format", hits))
    targets = {addr for addr, _ in hits}
    check(len(targets) == 1, ("player deadline getter", targets))
    [entry] = targets
    names = {name.rsplit("::", 1)[-1] for pc, name in m.symbols if pc == entry}
    print("shared getter", sorted(names), hex(entry))
    return entry


def player(path):
    m = Machine(path)
    scope = player_scope(m)
    pcs = [deadline_entry(m)] + [m.pick(f"::{b}{scope}{c}") for _, b, c in KEYS[1:]]
    x = [p for p, n in m.symbols if n.endswith(f"::GraphwarTurnManager{scope}server_deadline")]
    check(len(set(x)) <= 1, "ambiguous previous timer getter")
    pcs.extend(sorted(set(x)))
    return str(path), m, False, [(p, min(a for a, _ in m.symbols if a > p) - p) for p in pcs]


def instructions(m, a, span):
    dis = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM) if a else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    dis.detail = True
    start, n = span
    return list(dis.disasm(m.rd(start, n), start))


def android_panel(path):
    """Inspect both read sites and run the display paths, without assuming generic symbols."""
    m = A64(path)
    rows = subprocess.check_output(["nm", "-SC", "--defined-only", path], text=True)
    check(m.data == path.read_bytes(), "Android player changed during inspection")
    symbols = []
    sites = []
    for row in rows.splitlines():
        fields = row.split(maxsplit=3)
        if len(fields) == 4 and fields[2] in ("t", "T"):
            symbols.append((int(fields[0], 16), int(fields[1], 16), fields[3]))
    for module, owner, method in KEYS:
        name = f"gw2_rebuild::{module}::{owner}"
        forms = (f"<{name}>::{method}", f"{name}::{method}")
        [entry] = [(p, n) for p, n, label in symbols if label in forms]
        sites.append(entry)
    print(path, "Android read sites and panel only")
    read_sites(path.name, m, True, sites, False, panel_symbols={p: label for p, _, label in symbols})


def call_target(m, ins, a):
    if ins.mnemonic not in ("call", "bl"):
        return None
    op = ins.operands[0]
    if op.type == cs.CS_OP_IMM:
        return op.imm
    if not a and op.type == cs.CS_OP_MEM and op.mem.base == cs.x86.X86_REG_RIP and not op.mem.index:
        return m.rq(ins.address + ins.size + op.mem.disp)
    return None


def read_sites(label, m, a, sites, previous, *, panel_symbols=None):
    getter = sites[0][0]
    targets = {getter}
    if previous:
        targets.update(p for p, _ in sites[3:])
    callers = []
    if label == "linux":
        anchor = instructions(m, False, (0x3C30C1, 6))
        check(len(anchor) == 1 and call_target(m, anchor[0], False) == 0x3C2530, "GOT control")
    for i in (1, 2):
        ops = instructions(m, a, sites[i])
        hits = [(j, key) for j, ins in enumerate(ops) if (key := call_target(m, ins, a)) in targets]
        role = "room" if i == 1 else "panel"
        if previous and i == 1 and len(targets) == 1 and not hits:
            # Confirm that the room reads the fields inside handle_tick in the frame test.
            callers.append("room=no-direct-edge")
            continue
        check(len(hits) == 1, (label, role, "expected one shared getter call", hits))
        [(j, target)] = hits
        if previous and i == 1:
            check(len(sites) == 4, "unexpected shared call in previous room")
        check(
            target == (sites[3][0] if previous and i == 1 else getter),
            (label, role, "getter target", target),
        )
        # The originals compare the full flag in the room, and just bit 0 on the panel.
        server = i == 1 and not previous

        def branch(ins):
            if a:
                if server:
                    return ins.mnemonic == "cmp" and ins.op_str == "w0, #1"
                branches = ("tbz",) if isinstance(m, Modules) else ("tbz", "tbnz")
                return ins.mnemonic in branches and ins.op_str.startswith("w0, #0, ")
            return (ins.mnemonic, ins.op_str) == (
                ("cmp", "eax, 1") if server else ("test", "al, 1")
            )

        tests = [ins for ins in ops[j + 1 : j + 6] if branch(ins)]
        if a and role == "panel" and not isinstance(m, Modules) and not tests:
            # A second stack spill can put the bit test one instruction later.
            # Keep the release sequence straight-line and the result registers live.
            prefix = ops[j + 1 : j + 6]
            check([op.mnemonic for op in prefix] == ["ldr", "sub", "str", "sub", "str"],
                  (label, "unexpected panel prefix"))
            for op in prefix:
                check(not {"x0", "w0", "x1", "w1"}.intersection(
                    op.reg_name(reg) for reg in op.regs_access()[1]
                ), (label, "clobbered deadline"))
            tests = [ins for ins in ops[j + 6 : j + 7] if branch(ins)]
        check(len(tests) == 1, (label, role, "flag check", tests))
        if a and role == "panel" and not isinstance(m, Modules):
            from turn_panel_arm import validate_arm_panel
            validate_arm_panel(m, ops, j, tests[0], panel_symbols)
        callers.append(f"{role}={ops[j].address:#x}->{target:#x},test={tests[0].address:#x}")
    print(label, *callers)


def direct(label, m, a, sites, previous):
    turn, arc = m.alloc(32), m.alloc(144)
    m.wr(turn + 24, pack("<Q", arc))
    m.wr(arc, pack("<3Q", 8, 1, 0))
    off = 64 if isinstance(m, Modules) else 56
    regs = (
        (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1)
        if a
        else (x86.UC_X86_REG_RAX, x86.UC_X86_REG_RDX)
    )
    for i in [0, 3] if previous and len(sites) > 3 else [0]:
        entry = sites[i][0]
        projection = "raw" if not previous else ("low-bit" if i == 0 else "equals-one")
        n = 0
        for f, t in product((0, 1, 2, 3, 255, 256, 257, 0x80000001, MASK), (0, 0x12345678, MASK)):
            m.wr(arc + off, pack("<II", f, t))
            if previous:
                m.uc.reg_write(regs[1], 0x72ED34C1)
            m.invoke(entry, turn)
            flag, tick = (m.uc.reg_read(reg) & MASK for reg in regs)
            expected = (f & 1 if i == 0 else int(f == 1)) if previous else f
            check(flag == expected, (label, "timer flag", hex(entry), f, t, flag, expected))
            # None's payload is not part of the rebuilt Option<u32> contract.
            if not previous or flag:
                check(tick == t, (label, "timer payload", hex(entry), f, t, tick))
            check(m.rd(arc + off, 8) == pack("<II", f, t), "getter modified fields")
            n += 1
        print(hex(entry), projection, n, "getter inputs")


def setup(label, m, a, sites, previous):
    addr = sites[1][0]
    g, q, e, s, empty = [m.alloc(i) for i in (304, 88, 72, 72, 32)]
    m.wr(empty, b"\xff" * 32)
    m.wr(g + 232, pack("<6Q", empty, 0, 0, 0, 12345, 67890))
    m.wr(g + 216, pack("<Q", q))
    m.wr(q, pack("<3Q", 8, 1, 0))
    ip = arm.UC_ARM64_REG_PC if a else x86.UC_X86_REG_RIP
    trace = []

    def mem(u, access, p, n, v, _):
        if access == UC_MEM_READ:
            v = int.from_bytes(m.rd(p, n), "little")
        trace.append((u.reg_read(ip), p - g, "R" if access == UC_MEM_READ else "W", n, v))

    for off in (192, 196, 284, 288):
        m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, mem, begin=g + off, end=g + off)
    m.uc.ctl_flush_tb()
    cases = [
        (0, 100, 101),
        (1, 100, 99),
        (1, 100, 100),
        (1, 100, 101),
        (1, 0, 0),
        (1, 0, 1),
        (1, MASK, 0),
        (1, MASK, MASK),
        (1, 0x7FFFFFFF, 0x80000000),
    ]
    counts = []
    for (enabled, due, now), role in product(cases, (0, 1)):
        trace.clear()
        m.wr(g + 284, bytes([role, 0, 0, 0, 6]))
        m.wr(g + 192, pack("<II", enabled, due))
        m.wr(e, pack("<QI", HIGH, now))
        m.wr(q + 24, pack("<7Q", 1, s, 0, 0, 0, 8, 0))
        m.wr(s, b"\0" * 72)
        m.invoke(addr, g, e)
        ok = bool(enabled and now > due and role)
        counts.append(ok)
        flag, tick, server = (192, "R", 4, enabled), (196, "R", 4, due), (284, "R", 1, role)
        expected = [(288, "R", 1, 6)]
        if previous:
            expected.append(server)
            if role:
                expected.append(flag)
                if enabled:
                    expected.append(tick)
        else:
            expected.append(flag)
            if enabled:
                expected.append(tick)
                if now > due:
                    expected.append(server)
        if ok:
            expected += [(192, "W", 4, 0), (288, "W", 1, 1)]
        check([r[1:] for r in trace] == expected, (label, enabled, due, now, role, trace, expected))
        check(m.rd(g + 192, 8) == pack("<II", 0 if ok else enabled, due), "return deadline")
        check(m.rd(g + 288, 1) == bytes([1 if ok else 6]), "phase")
        check(m.rd(q, 24) == pack("<3Q", 8, 1, 0), "queue ownership")
        check(m.rd(q + 24, 32) == pack("<4Q", 1, s, 0, int(ok)), "queue slots")
        check(m.rd(s, 9) == (pack("<QB", HIGH + 30, 1) if ok else bytes(9)), "GameStateInfo header")
        if ok and due == 100:
            print("handle_tick", hex(addr), "setup guard", *(f"{pc:#x}" for pc, *_ in trace))
    check(sum(counts) == 3, "transition coverage")
    print(len(counts), "return checks,", sum(counts), "Setup payloads")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--original-only", action="store_true")
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--android-panel", type=Path, action="append", default=[],
                        help="ARM64 player read sites and panel only, including legacy symbols")
    parser.add_argument(
        "--return-only", action="store_true", help="Check only handle_tick's post-turn guard"
    )
    opts = parser.parse_args()
    paths = opts.player + opts.previous
    if opts.original_only == bool(paths or opts.android_panel):
        parser.error("supply --player/--previous/--android-panel or explicitly --original-only")
    if opts.android_panel and opts.return_only:
        parser.error("--return-only excludes panel checks")
    platforms = player_elf_machines(paths, opts.android_panel)
    check(all(platforms[path] == 62 for path in paths), "expected Linux x86-64")
    check(all(platforms[path] == 183 for path in opts.android_panel), "expected Android ARM64")

    def run(row, previous):
        if not opts.return_only:
            read_sites(*row, previous)
            direct(*row, previous)
        else:
            print(row[0], "setup guard only")
        setup(*row, previous)

    seen = []
    for row in originals():
        seen.append(row[0])
        run(row, False)
    check(len(seen) == len(set(seen)) == 5, "missing reference platform")
    for path in paths:
        gc.collect()
        run(player(path), path in opts.previous)
    for path in opts.android_panel:
        gc.collect()
        android_panel(path)


if __name__ == "__main__":
    main()

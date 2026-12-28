#!/usr/bin/env python3
"""When does the recorder consult its prior state?

Use synthetic preallocated recorder/clock objects and only heapless input events.
Run the original or rebuilt event handler, including event clone and vector clear.
Stub clock lookup and save_game. No files, engine, or room are involved.
"""

import argparse
from struct import pack
from collections import Counter
from itertools import product
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import arm64_const as arm, x86_const as x86

from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from player_machine import Machine, player_elf_machines
from replay_storage_pair import REF, TAG, MASK, words, check
from windows_machine import WindowsMachine


# Prior-state read sites for Setup and EndingGame respectively. These are
# observations about the supplied builds, not function addresses in a player.
PRIOR = {
    "Linux": (0x3D510A, 0x3D519F),
    "Android": (0x3D7C80, 0x3D7D5C),
    "Windows": (0x18018CCEE, 0x18018CD7D),
    "Mac x86_64": (0x4C6A6, 0x4C6F7),
    "Mac arm64": (0xEF7EC, 0xEF84C),
}


def initial_x86(m, ctor, expected=None):
    # Audit the actual immediate byte used for None, not a toolchain guess.
    code = Cs(CS_ARCH_X86, CS_MODE_64).disasm(m.rd(ctor, 160), ctor)
    [mov] = [
        ins
        for ins in code
        if ins.mnemonic == "mov" and ins.op_str.startswith("byte ptr [rax + 0x48], ")
    ]
    init = int(mov.op_str.rsplit(", ", 1)[1], 0)
    check(
        init in (8, 255) and (expected is None or init == expected),
        "initial recorder state",
    )
    print("initial", hex(mov.address), init)
    return init


def linux(path):
    m = Machine(path or REF, reference=path is None)
    if not path:
        return m, (0x3D4FA0, 0x46D040, 0x3D5740), True, initial_x86(m, 0x3D5260, 8)
    rec = "<gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder>::"
    clock = m.pick(
        "::get_module_wk::<gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler>"
    )
    return (
        m,
        (m.one(rec + "save_event"), clock, m.one(rec + "save_game")),
        False,
        initial_x86(m, m.one(rec + "new")),
    )


def originals():
    yield "Linux", linux(None)
    ad = AndroidOracle()
    check(
        ad.rd(0x3D7E74, 4) == pack("<I", 0x52800117)
        and ad.rd(0x3D7FD0, 4) == pack("<I", 0x39012017),
        "Android mov w23, #8 and strb w23",
    )
    yield "Android", (ad, (0x3D7B54, 0x4A34C4, 0x3D8184), True, 8)
    w = WindowsMachine()
    owner = ("graphwar_game_recorder", "GraphwarGameRecorder")
    w.method(owner, "save_game", 0x18D320)
    check(
        any(
            "GraphwarGameRecorder19subscribe_to_events" in n
            for n in w.text[0x18018CB80]
        ),
        "COFF closure",
    )
    yield (
        "Windows",
        (
            w,
            (0x18018CB80, 0x1800534F0, 0x18018D320),
            True,
            initial_x86(w, w.method(owner, "new", 0x18CE30), 8),
        ),
    )
    mac = images()
    rec = "<graphwarrust::graphwar_game_recorder::GraphwarGameRecorder>::"
    for arch, sites in (
        ("x86_64", (0x4C5F0, 0x71EA0, 0x4CC00)),
        ("arm64", (0xEF710, 0x260B0, 0xEFC0C)),
    ):
        obj = mac[arch]
        check(
            (obj.one(rec + "save_event"), obj.one(rec + "save_game")) == sites[::2],
            arch,
        )
        m = MachMachine(obj)
        if m.arm:
            check(
                m.rd(0xEF918, 8) == pack("<2I", 0x52801FE8, 0x39012008),
                "Mac mov w8, #255 and strb w8",
            )
        else:
            initial_x86(m, obj.one(rec + "new"), 255)
        yield "Mac " + arch, (m, sites, False, 255)


def compare(label, spec, previous=False):
    m, (entry, get_clock, save), closure, none = spec
    is_arm = isinstance(m, AndroidOracle) or getattr(m, "arm", False)
    pc = arm.UC_ARM64_REG_PC if is_arm else x86.UC_X86_REG_RIP
    arg = (
        arm.UC_ARM64_REG_X0
        if is_arm
        else (
            x86.UC_X86_REG_RCX if isinstance(m, WindowsMachine) else x86.UC_X86_REG_RDI
        )
    )
    me, vector, event, tick = (m.alloc(n) for n in (80, 160, 72, 96))
    body = me + 24
    last = body + 48
    length = body + 16
    log, access = [], Counter()

    def stub(u, address, *_):
        if address == get_clock:
            check(u.reg_read(arg) == body + 40, "module lookup")
            log.append("clock")
            u.reg_write(arm.UC_ARM64_REG_X0 if is_arm else x86.UC_X86_REG_RAX, tick)
        else:
            check(u.reg_read(arg) == body and m.rq(length) == 2, "save_game")
            log.append("save")
        if is_arm:
            u.reg_write(pc, u.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = u.reg_read(x86.UC_X86_REG_RSP)
            u.reg_write(x86.UC_X86_REG_RSP, sp + 8)
            u.reg_write(pc, m.rq(sp))

    def trace(u, op, address, width, value, _):
        if address <= last < address + width:
            check((address, width) == (last, 1), "unexpected overlapping access")
            if op == UC_MEM_READ:
                at = u.reg_read(pc)
                if label in PRIOR:
                    check(
                        state in (1, 6) and at == PRIOR[label][int(state == 6)],
                        (label, state, hex(at)),
                    )
                access[at] += 1
                log.append("prior")
            else:
                log.append(("write", value))
        if op != UC_MEM_READ and address <= length < address + width:
            check((address, width) == (length, 8), "length write")
            log.append(("length", value))

    for address in (get_clock, save):
        m.uc.hook_add(UC_HOOK_CODE, stub, begin=address, end=address)
    m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, trace, begin=body, end=last)
    m.uc.ctl_flush_tb()
    counts = Counter()
    outputs = []
    # prior=None is the constructor sentinel. state=None is a control
    # ClearObstacles (tag 39). The prior vector has one more such entry.
    for prior, state in product([None, *range(8)], repeat=2):
        before = none if prior is None else prior
        raw = words(TAG + 39) if state is None else words(TAG + 30, state)
        prefix = words(1, 3, 0 if closure else MASK)
        m.wr(me, prefix + words(2, vector, 1, me, 8, 8, before))
        m.wr(vector, words(TAG + 39) + bytes(64) + words(5) + bytes(80))
        m.wr(event, raw.ljust(72, b"\0"))
        m.wr(tick, words(4, 1, 0) + bytes(64) + words(123))
        log.clear()
        m.invoke(entry, me + 48 if closure else body, event)
        check(m.rd(me, 24) == prefix and m.rq(tick) == 3, "borrow and release")
        check(
            m.rd(vector + 80, len(raw[:9])) == raw[:9],
            "cloned payload",
        )
        check(m.rd(vector + 152, 4) == words(123)[:4], "recorded tick")
        clear = state == 1 and prior == 6
        saving = state == 6 and prior != 6
        expected = ["clock", ("length", 2)]
        if state is not None:
            if previous or state in (1, 6):
                expected.append("prior")
            if clear:
                expected.append(("length", 0))
            expected.append(("write", state))
            if saving:
                expected.append("save")
        check(log == expected, (label, prior, state, log, expected))
        check(m.rq(length) == (0 if clear else 2), "final length")
        after = m.rd(last, 1)[0]
        check(after == (before if state is None else state), "final state")
        counts.update(
            reads=log.count("prior"),
            writes=log.count(("write", state)),
            saves=log.count("save"),
            clears=log.count(("length", 0)),
        )
        outputs.append((None if after == none else after, m.rq(length), "save" in log))
    check(len(outputs) == 81, "state matrix")
    check(sum(access.values()) == counts["reads"], "missing read site")
    check(
        counts
        == {"reads": 72 if previous else 18, "writes": 72, "saves": 8, "clears": 1},
        counts,
    )
    print(
        label,
        hex(entry),
        "cases",
        len(outputs),
        dict(counts),
        {hex(a): v for a, v in access.items()},
    )
    return outputs


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument("--previous", type=Path, action="append", default=[])
    args = ap.parse_args()
    if not __debug__ or not (args.player or args.previous):
        ap.error("enable assertions and specify a Linux player library")
    check(
        set(player_elf_machines(args.previous, args.player).values()) == {62},
        "expected x86-64 ELF",
    )
    expected = None
    seen = set()
    for label, spec in originals():
        check(label not in seen, label)
        seen.add(label)
        rows = compare(label, spec)
        if expected is None:
            expected = rows
        check(rows == expected, label)
    check(seen == PRIOR.keys(), "reference set")
    for paths, previous in ((args.player, False), (args.previous, True)):
        for path in paths:
            check(compare(path, linux(path), previous) == expected, "outputs differ")


if __name__ == "__main__":
    main()

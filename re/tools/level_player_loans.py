#!/usr/bin/env python3
"""C-33. Five startup borrow guards on a Linux player root.

Run complete button selection and RefCell instructions. The backend internals
are stubbed at level_key_sites boundaries. Resolve the failure Location from
the branch at each borrow, including an inc fused with the next borrow test.
With --dispatch, exercise receiver replacement and busy paths on a fresh
guest via the original-image driver. These injections cannot show UI reachability.
"""

from argparse import ArgumentParser
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_MEM_READ

from level_key_sites import LinuxProbe, callee, eq, linux_machine, MASK
from level_button_loans import Driver, SOURCE, LEVEL, ROOM, KEY
from linux_history_contracts import CS, relative
from player_machine import IP


def sites(m, log, count):
    panic = m.pick("core::cell::panic_already_borrowed")
    found = []
    for stage, pc, k in log:
        op, branch = list(CS.disasm(m.rd(pc, 18), pc))[:2]
        if branch.mnemonic != "jne":
            eq(stage, "release")
            continue
        eq(op.mnemonic, "cmp" if stage == "load" else "inc")
        if stage == "load":
            eq(op.operands[1].imm, 0)
        failed = branch.operands[0].imm
        first, second = list(CS.disasm(m.rd(failed, 18), failed))[:2]
        eq(
            (first.mnemonic, first.op_str[:4], callee(m, second)),
            ("lea", "rdi,", panic),
        )
        ref = relative(first)
        name, n, row, col = unpack("<QQII", m.rd(ref, 24))
        eq(n, len(SOURCE))
        eq(m.rd(name, n), SOURCE)
        eq(k, len(found))
        found.append((failed, ref, panic, (row, col)))
    eq(len(found), count)
    return found


def validate(groups, shared, both):
    level, room = groups
    eq((len(level), len(room)), (3, 2))
    eq(len(set(level + room)), 3 if shared else 5)
    if shared:
        eq(room, level[:2])
        return
    start, col = level[0]
    eq(level, [(start, col), (start + 1, col), (start + 3, col)])
    if both:
        start2, col2 = room[0]
        eq(col - col2, 4)
        eq(room, [(start2, col2), (start2 + 1, col2)])


def negative(groups, shared, both):
    level, room = groups
    errors = [(level[1:] + level[:1], room), (level[:2], room), (level, [room[0]] * 2)]
    errors.append((level, level[:2]) if not shared else (level, room[::-1]))
    for altered in errors:
        try:
            validate(altered, shared, both)
        except AssertionError:
            continue
        raise AssertionError(
            "borrow locations accepted despite swapped or missing sites"
        )
    return len(errors)


def inspect(path, variant, shared, both, mutants, dispatch):
    m = linux_machine(path, False)
    p = LinuxProbe(("dispatch/" if dispatch else "inline/") + variant, m)
    backend = p.backends[0]
    q = backend + 16

    def read(u, kind, addr, n, value, _):
        eq((addr, n), (q, 8))
        k = sum(
            1
            for e in p.trace
            if isinstance(e, tuple) and e[0] == "borrow" and e[-1] == MASK
        )
        state = m.rq(q)
        eq(state in (0, MASK), True)
        log.append(("load" if state == 0 else "release", u.reg_read(IP), k))

    m.uc.hook_add(UC_HOOK_MEM_READ, read, begin=q, end=q + 7)
    groups, guards = [], []
    for cmd, n in ((LEVEL, 3), (ROOM, 2)):
        p.guard, p.rotate, p.stale, p.changes = None, False, 0, {}
        p.calls, p.pcs, p.handler_count, p.trace = {}, {}, 0, []
        m.wq(p.root + p.rc_offset, backend)
        m.wr(backend, pack("<3Q", 3, 1, 0))
        m.wq(backend + 0x78, p.no_server)
        m.wq(backend + 0x1F8, 0)
        m.wr(p.command, cmd)
        p.put(KEY)
        log = []
        m.invoke(p.button, p.root, p.command, len(cmd))
        eq(m.rq(p.root + p.rc_offset), backend)
        eq(m.rd(backend, 24), pack("<3Q", 3, 1, 0))
        eq(p.handler_count, int(cmd == LEVEL and not dispatch))
        if dispatch:
            p.check_dispatch(n)
        take, release = ("borrow", 0, MASK), ("borrow", 0, 0)
        expected = [
            take,
            "start_server",
            *([] if dispatch else ["start"]),
            release,
            take,
            "start_client_to_local_server",
            release,
        ]
        if cmd == LEVEL:
            expected = [
                ("key", 0xB0),
                *expected,
                take,
                ("key", 0xB8),
                ("key", 0xC0),
                *([] if dispatch else ["wait"]),
                "setup_level",
                release,
            ]
        eq([event for event in p.trace if event != "backend"], expected)
        info = sites(m, log, n)
        found = [entry[-1] for entry in info]
        if dispatch:
            for i, site in enumerate(info):
                ret = p.edges[i][p.calls[i]]
                guards.append((p.pcs[f"rc{i + 1}"], ret, *site))
        groups.append(found)
        reads = [pc for k, pc in p.pcs.items() if k.startswith("rc")]
        eq(len(reads) == p.trace.count("backend") and 1 <= len(reads) <= n, True)
        print(
            cmd.decode(),
            "root reads",
            *map(hex, reads),
            "guards",
            *[f"{line}:{col}" for line, col in found],
        )
    validate(groups, shared, both)
    if mutants:
        print("rejected", negative(groups, shared, both))
    if dispatch:
        for field in (0, 1, 3):
            eq(len({site[field] for site in guards}), 5)
        guest = linux_machine(path, False)
        driver = Driver(
            "linux",
            guest,
            p.button,
            p.targets,
            guards,
            slot=p.rc_offset,
            key=0xB8,
            port=p.rc_offset + 0x90,
        )
        print("unchanged=2 rotated=2 busy=10 rejected", driver.suite(mutants))


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument(
        "--dispatch",
        action="store_true",
        help="require both branches in the player button dispatcher",
    )
    p.add_argument(
        "--shared",
        action="store_true",
        help="prior source with only three distinct sites",
    )
    p.add_argument(
        "--paired",
        action="store_true",
        help="also require adjacent room guards, four columns left of level guards",
    )
    for flag in ("--player", "--video"):
        p.add_argument(flag, action="append", type=Path, default=[])
    opt = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if not (opt.player or opt.video):
        p.error("provide at least one player")
    if opt.shared and (opt.paired or opt.dispatch):
        p.error("shared is incompatible with paired or dispatch")
    seen = set()
    for variant in ("player", "video"):
        for path in getattr(opt, variant):
            key = path.stat()
            ident = key.st_dev, key.st_ino
            eq(ident in seen, False)
            seen.add(ident)
            inspect(path, variant, opt.shared, opt.paired, opt.negative, opt.dispatch)


if __name__ == "__main__":
    main()

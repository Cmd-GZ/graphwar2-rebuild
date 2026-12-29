#!/usr/bin/env python3
"""Follow end-turn target scans through the return from set_state(Waiting).

The end-turn callback and set_state execute as guest code under Unicorn. Supply synthetic
Rc handles, both teams alive and get_alive results. Intercept queue, life and
turn calls. Change the synthetic HashSet storage only in the marked control,
at the first target borrow release, to distinguish re-reading the table header
from resuming a saved iterator. This operation is only a diagnostic control.
"""

import argparse
from pathlib import Path
import struct
import subprocess

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as a

from crossarch_emu import A64
from module_container_oracle import AndroidOracle
from linux_oracle import LinuxOracle, _require as check
from player_machine import AX, CX, DI, DX, IP, SI, SP, Machine, player_elf_machines
from target_reset_order import MASK, MUT, REF, addresses
from v3_gap_b6_backend_drop import disasm_x64, resolve_x64_call

X64 = dict(REF, advance=0x463DA0, pending=0x463460, state=0x4780C0)
ARM = dict(
    entry=0x4ABC00,
    count=0x3D7A40,
    teams=0x4A93D8,
    targets=0x4A4158,
    life=0x4A48E4,
    turn=0x4A2FBC,
    get=0x4979A8,
    set=0x497BB0,
    advance=0x49B3E8,
    pending=0x49AA78,
    state=0x4AE398,
)
# Flag, entity roster in bucket order, synthetic Option<bool>s, pre-existing
# shared target borrow, optional replacement list at the first release.
IDS = (42, 7, MASK, 0)
CASES = (
    (False, IDS, (), 0, None),
    (True, (), (), 0, None),
    (True, IDS, (0, 2, 0, 2), 0, None),
    (True, IDS, (1,), 0, None),
    (True, IDS, (2, 0, 1), 1, None),
    (True, IDS, (0, 2, 1), 0, (99, 100)),
    (True, IDS, (1,), 0, ()),
)


class Arm(A64):
    pick = Machine.pick


def legacy_sites(m):
    # Recheck the erased Life and Turn getters against two distinct callers.
    getters = {
        p
        for p, s in m.symbols
        if s.endswith("::GraphwarModuleContainer::get_module_wk")
    }

    def calls(pc):
        end = min(q for q, _ in m.symbols if q > pc)
        if isinstance(m, Arm):
            insns = list(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(m.rd(pc, end - pc), pc))
            check(insns and len(insns) * 4 == end - pc, ("incomplete ARM64 range", hex(pc)))
            return [
                target for _, _, op, arg in insns
                if op == "bl" and (target := int(arg[1:], 0)) in getters
            ]
        return [
            d[0]
            for i in disasm_x64(m.rd(pc, end - pc), pc)
            if i.mnemonic == "call"
            and (d := resolve_x64_call(i, m.relative_slots))
            and d[0] in getters
        ]

    entry = m.pick("::GraphwarGameStateManager::queue_end_turn_trigger::{{closure}}")
    teams = m.pick("::GraphwarGameStateManager::get_alive_teams")
    state = m.pick("::GraphwarGameStateManager::set_state")
    targets, life, tick, turn = calls(entry)
    check(len({targets, life, tick, turn}) == 4)
    check(set(calls(teams)) & set(calls(entry)) == {life})
    check(set(calls(state)) == {turn})
    if isinstance(m, Arm):
        check(calls(state) == [turn, turn] and len(calls(teams)) == 2, "ARM64 getter sites")
    return dict(
        entry=entry,
        teams=teams,
        state=state,
        targets=targets,
        life=life,
        turn=turn,
        get=m.pick("::GraphwarLifeManager::get_alive"),
        set=m.pick("::GraphwarLifeManager::set_alive"),
        advance=m.pick("::GraphwarTurnManager::next_turn"),
        pending=m.pick("::GraphwarTurnManager::get_current_turn_soldiers"),
        count=m.pick("::GraphwarEventQueue::add_event"),
    )


def load(path, arm):
    if path is None:
        return (AndroidOracle(), ARM) if arm else (LinuxOracle(), X64)
    if arm:
        m = Arm(str(path))
        lines = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
        m.symbols = [
            (int(pc, 16), name)
            for pc, _, name in (row.split(None, 2) for row in lines.splitlines())
        ]
    else:
        m = Machine(path)
    if any(n.endswith("::GraphwarGameStateManager::set_state") for _, n in m.symbols):
        return m, legacy_sites(m)
    return m, dict(
        addresses(m),
        advance=m.pick("::GraphwarTurnManager>::next_turn"),
        pending=m.pick("::GraphwarTurnManager>::get_current_turn_soldiers"),
        state=m.pick("::GraphwarGameStateManager>::set_state"),
    )


def q(*xs):
    return struct.pack("<" + "Q" * len(xs), *xs)


def expected(on, ids, answers, prior, swapped):
    events = [("turn-count",), ("teams",)]
    if on:
        events.extend([("targets",), ("life",), ("target-loan", prior + 1)])
        for item in ids[: len(answers)]:
            events.extend([("life-loan", 1), ("get", item), ("life-loan", 0)])
        events.append(("target-loan", prior))
        if 1 in answers:
            events.append(("target-loan", prior + 1))
            for item in ids if swapped is None else swapped:
                events.extend([("life-loan", MUT), ("set", item), ("life-loan", 0)])
            events.append(("target-loan", prior))
        events.extend([("life-rc", 1), ("target-rc", 1)])
    return events + [
        ("turn",),
        ("turn-loan", MUT),
        ("advance",),
        ("turn-loan", 0),
        ("state",),
        ("publish",),
        ("turn",),
        ("turn-loan", 1),
        ("pending",),
        ("turn-loan", 0),
        ("turn-rc", 2),
        ("turn-rc", 1),
    ]


def run(path, arm, trace):
    m, sites = load(path, arm)
    u = m.uc
    pc, sp, result, result2 = (
        (a.UC_ARM64_REG_PC, a.UC_ARM64_REG_SP, a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1)
        if arm
        else (IP, SP, AX, DX)
    )
    args = (
        (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2, a.UC_ARM64_REG_X3)
        if arm
        else (DI, SI, DX, CX)
    )
    gsm, queue, targets, life, turn = (m.alloc(n) for n in (296, 128, 128, 128, 128))
    handles = {"targets": targets, "life": life, "turn": turn}
    stack = 0x7000000000
    u.mem_map(stack, 0x10000)
    end = stack + 0xF000
    pending = m.alloc(8)
    m.wr(pending, struct.pack("<II", 87, 88))

    def add(*event):
        log.append(event)
        if trace:
            print(hex(u.reg_read(pc)), *event)

    def table(ids):
        ctrl = (m.alloc(128) + 79) & -16
        m.wr(targets + 48, q(ctrl, 15, 14 - len(ids), len(ids)))
        m.wr(ctrl, bytes(len(ids)) + b"\xff" * (16 - len(ids)))
        for i, item in enumerate(ids):
            m.wr(ctrl - 4 * (i + 1), struct.pack("<I", item))

    def change(u, access, p, n, value, key):
        nonlocal exchanged
        check(n == 8, (key, p, n))
        value &= MUT
        add(key, value)
        if (
            key == "target-loan"
            and value == 0
            and swapped is not None
            and not exchanged
        ):
            check(prior == 0)
            table(swapped)
            exchanged = True

    def site(u, address, n, key):
        x, y, z, w = (u.reg_read(r) for r in args)
        answer = 0
        if key == "count":
            check(x == queue + 24 and m.rq(queue + 16) == MUT)
            tag = m.rq(y) - (1 << 63)
            if tag == 58:
                check(m.rd(y + 8, 4) == struct.pack("<I", 3))
                add("turn-count")
            else:
                check(tag == 30 and m.rd(y + 8, 1) == b"\x02", tag)
                check(m.rd(gsm + 288, 1) == b"\x02" and m.rq(turn) == 2)
                add("publish")
        else:
            check(m.rq(queue + 16) == 0)
        if key == "teams":
            check(x == gsm)
            answer = 1
            u.reg_write(result2, 1)
            add(key)
        if key in handles:
            check(x == gsm + 224)
            if key == "turn":
                check(m.rq(targets) == m.rq(life) == 1)
                check(m.rq(targets + 16) == prior and m.rq(life + 16) == 0)
                check(m.rq(turn + 16) == 0)
            answer = handles[key]
            m.wr(answer, q(m.rq(answer) + 1))
            add(key)
        if key in ("get", "set"):
            check(x == life + 24)
            check(
                m.rq(targets + 16) == prior + 1
                and m.rq(life + 16) == (1 if key == "get" else MUT)
            )
            if key == "set":
                check(z & 255 == 1 and w & 1 == 0)
            else:
                answer = next(replies)
            add(key, y & MASK)
        if key == "advance":
            check(x == turn + 24 and m.rq(turn + 16) == MUT and m.rq(turn) == 2)
            add(key)
        if key == "state":
            check(x == gsm and y & 255 == 2)
            check(m.rq(turn) == 2 and m.rq(turn + 16) == 0)
            add(key)
            return
        if key == "pending":
            check((x if arm else y) == turn + 24)
            check(m.rq(turn) == 3 and m.rq(turn + 16) == 1)
            answer = u.reg_read(a.UC_ARM64_REG_X8) if arm else x
            m.wr(answer, q(2, pending, 2))
            add(key)
        u.reg_write(result, answer)
        if arm:
            u.reg_write(pc, u.reg_read(a.UC_ARM64_REG_LR))
        else:
            base = u.reg_read(sp)
            u.reg_write(pc, m.rq(base))
            u.reg_write(sp, base + 8)

    for key, address in sites.items():
        if key != "entry":
            u.hook_add(UC_HOOK_CODE, site, key, begin=address, end=address)
    for name, ptr in (("target", targets), ("life", life), ("turn", turn)):
        for d, label in ((0, "rc"), (16, "loan")):
            u.hook_add(
                UC_HOOK_MEM_WRITE,
                change,
                name + "-" + label,
                begin=ptr + d,
                end=ptr + d + 7,
            )
    for case in CASES:
        on, ids, answers, prior, swapped = case
        replies = iter(answers)
        exchanged = False
        log = []
        m.wr(gsm, bytes(296))
        m.wr(gsm + 216, q(queue))
        m.wr(gsm + 280, struct.pack("<I", 2))
        m.wr(gsm + 285, bytes([on]))
        m.wr(gsm + 288, b"\x05")
        m.wr(gsm + 72, q(0, 4, 0))
        for p in (queue, targets, life, turn):
            m.wr(p, q(1, 1, prior if p == targets else 0))
        table(ids)
        u.reg_write(args[0], 1)
        u.reg_write(args[1], gsm)
        if arm:
            u.reg_write(sp, end - 16)
            u.reg_write(a.UC_ARM64_REG_LR, end)
        else:
            u.reg_write(sp, end - 24)
            m.wr(end - 24, q(end))
        u.emu_start(sites["entry"], end, count=4096)
        check(u.reg_read(pc) == end and u.reg_read(sp) == end - 16, hex(u.reg_read(pc)))
        check(exchanged == (swapped is not None))
        check(m.rd(gsm + 72, 24) == q(2, pending, 2))
        check(log == expected(*case), (case, log))
        for p in (queue, targets, life, turn):
            check(m.rd(p, 24) == q(1, 1, prior if p == targets else 0))
    print(
        path or ("Android" if arm else "Linux"),
        hex(sites["entry"]),
        len(CASES),
        "cases",
    )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--trace", action="store_true")
    args = p.parse_args()
    players = player_elf_machines(args.player)
    run(None, False, args.trace)
    run(None, True, args.trace)
    for path, machine in players.items():
        run(path, machine == 183, args.trace)


if __name__ == "__main__":
    main()

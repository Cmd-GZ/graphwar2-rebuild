#!/usr/bin/env python3
"""Check the original Windows x64 replay client constructor, without the engine."""

import argparse
from collections import Counter
from struct import pack, unpack

import capstone as cs
from unicorn import UC_HOOK_CODE
from unicorn import x86_const as x86

from client_subscriptions import ClientSubscriptions, ROWS
from windows_broker_oracle import address
from windows_machine import WindowsMachine, _require as check
from windows_pe_check import IMAGE_BASE as B

MASK = (1 << 64) - 1


def registration_sites(m, start, adds):
    """Pair the 22 borrow-failure branches with the following add_module calls."""
    dis = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    dis.detail = True
    code_end = B + 0x132E94
    slots, locations = [], []
    for ins in dis.disasm(m.rd(start, code_end - start), start):
        if ins.mnemonic == "jne":
            check(len(locations) == len(slots))
            pc = ins.operands[0].imm
            check(m.rd(pc, 3) == b"\x48\x8d\x0d")
            loc = pc + 7 + unpack("<i", m.rd(pc + 3, 4))[0]
            index = len(locations)
            check(loc == B + 0x14DCDF8 - 24 * index)
            p, n, line, column = unpack("<QQII", m.rd(loc, 24))
            check(
                m.rd(p, n) == b"src/graphwar_game_client.rs"
                and (line, column) == (53 + index, 17)
            )
            locations.append((ins.address - B, pc - B, loc - B))
        if (
            ins.mnemonic == "call"
            and ins.bytes[0] == 0xE8
            and ins.operands[0].imm in adds
        ):
            check(len(locations) == len(slots) + 1)
            slots.append((ins.address, ins.operands[0].imm))
    check(
        len(locations) == len(slots) == len({pc for _, pc in slots}) == len(ROWS) == 22
    )
    check(locations[18] == (0x132D98, 0x13302F, 0x14DCC48))
    check(
        slots[17:20]
        == [
            (B + site, B + target)
            for site, target in (
                (0x132D8F, 0x4F0F0),
                (0x132DCF, 0x4F730),
                (0x132E0F, 0x4F7D0),
            )
        ]
    )
    return slots


def run(negative):
    m = WindowsMachine()
    check(m.pe.image_base == B)
    check(
        ROWS[18]["name"] == "FunctionHistoryRecorder"
        and ROWS[18]["subscriptions"] == [[35, "function_info_event"]]
    )
    ctor = m.method(("graphwar_game_client", "GraphwarGameClient"), "new", 0x1325D0)
    history = m.method(
        ("function_history_recorder", "FunctionHistoryRecorder"), "new", 0x1024A0
    )
    state = m.method(
        ("graphwar_game_state_manager", "GraphwarGameStateManager"), "new", 0x5CC90
    )
    sub = m.method(
        ("graphwar_event_handler", "GraphwarEventHandler"),
        "subscribe_to_event",
        0x134960,
    )
    adds = {
        p
        for p, names in m.text.items()
        if any("GraphwarModuleContainer10add_module17h" in n for n in names)
    }
    slots = registration_sites(m, ctor, adds)

    allocations = m.memory_imports()
    client, endpoint, tls = m.alloc(72), m.alloc(32), m.alloc(16)
    m.wr(endpoint, address(0))
    calls = Counter()

    def substitute(rva, fragment, value):
        check(any(fragment in n for n in m.text[B + rva]))

        def call(*_):
            calls[rva] += 1
            return value

        m.hook(B + rva, call)

    substitute(0xE2700, "thread_local2os20Storage", tls)
    substitute(0x12F2D10, "Instant3now", (321, 654321))
    modules, states = [], []
    table = ClientSubscriptions(m)
    recorder = None
    args = None

    def watch(uc, pc, *_):
        nonlocal args, recorder
        i = len(modules)
        a, b, c, d = (uc.reg_read(r) for r in m.ARGS)
        site = m.rq(uc.reg_read(x86.UC_X86_REG_RSP)) - 5
        if pc in (history, state):
            check(m.rq(c + 16) == MASK and m.rq(a) == b)
            if pc == state:
                check((i, site - B, d & 255) == (6, 0x132AD6, 0))
                states.append((a, b, c))
            else:
                check(args is None and (i, site - B) == (18, 0x132DC4))
                args = (a, b, c)
            return
        if pc == sub:
            vtable = m.rq(uc.reg_read(x86.UC_X86_REG_RSP) + 40)
            if table.subscribe(b, c, d, vtable) == 35:
                check(i == 18 and site == B + 0x10255C and recorder is None)
                check(args is not None and a == args[0])
                recorder = m.rq(d)
                check(
                    m.rd(recorder, 72)
                    == pack("<9Q", 1, 3, MASK, 0, 8, 0, recorder, *args[1:])
                )
            return
        check((site, pc) == slots[i])
        row = ROWS[i]
        check(allocations[b] == (24 + row["size"], 8))
        check(m.rq(a - 8) == MASK and m.rq(b) == 1 and m.rq(b + 16) == 0)
        table.add(row["name"], b)
        if i == 18:
            check(b == recorder and a == args[2] + 24)
        modules.append(b)

    for target in adds | {history, state, sub}:
        m.uc.hook_add(UC_HOOK_CODE, watch, begin=target, end=target)
    m.invoke(ctor, client, endpoint, 0, 0)
    check(len(modules) == 22)
    q, reg = m.rq(client), m.rq(client + 64)
    check(q == m.rq(client + 8) and states == [args] and args[1:] == (q, reg))
    check(m.rq(q) == 24 and m.rq(reg + 8) == 20 and m.rq(reg + 16) == 0)
    check(m.rq(reg + 48) == 22)
    callback = table.verify(client, recorder, negative)
    check(
        callback == B + 0x102480
        and any(
            "FunctionHistoryRecorder33subscribe_to_events_event_handler" in name
            for name in m.text[callback]
        ),
        "history callback",
    )
    print(f"history callback RVA {callback - B:#x}")
    check(calls == {0xE2700: 93, 0x12F2D10: 1} and m.rq(tls) == 93)
    print("Windows x64", m.pe.sha256)
    print(
        "RVA 0x1325d0 history 0x132dc4->0x1024a0 subscribe 0x10255c->0x134960 add 0x132dcf->0x4f730"
    )
    print(
        "locations 53..74:17 history 0x14dcc48 71:17 modules 22 subscriptions 69 tag35 1 queue_strong 24 registry_weak 20"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    run(parser.parse_args().negative)

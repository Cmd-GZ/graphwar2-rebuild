#!/usr/bin/env python3
"""Separate name delivery from the setup row's read of the same manager.

Keep all original receipt, borrows, queue draining and setup label writes.
The simulated transport and node substitutes come from setup_receive_order.
"""

import argparse
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from linux_oracle import REF_DIR, SHA256, emu, _require as check
from player_machine import DI, IP, SP, player_elf_machines
from setup_receive_order import Burst, N, P, PID, T

MAX = 2**64 - 1
ORIGINAL = {"weak": 0x46DF20, "get": 0x46BA20, "write": 0x519350, "update": 0x4C1E40}
NAME = "gw2_rebuild::graphwar_name_manager::GraphwarNameManager>"


def run(path, nested):
    client = Burst(path)
    m = client.m
    mods, names = client.refs[2], client.refs[7]
    locations = (
        ORIGINAL
        if path is None
        else {
            "weak": m.pick("::get_module_wk::<" + NAME),
            "get": m.pick("::get_module::<" + NAME),
            "write": m.pick("::GraphwarNameManager>::set_name"),
            "update": m.pick("::GraphwarSetupControl>::update_name"),
        }
    )
    labels = {p: k for k, p in locations.items()}
    check(len(labels) == 4)
    calls = []
    sites = []

    def visit(u, pc, *_):
        tag = labels[pc]
        who = u.reg_read(DI)
        if tag == "weak":
            check(m.rq(who) == m.rq(m.client + 64) == mods, (tag, m.rq(who), mods))
        else:
            first = {"get": mods + 24, "write": names + 24, "update": PID}[tag]
            check((who & 0xFFFFFFFF if tag == "update" else who) == first, (tag, who, first))
        guards = (m.rq(mods + 16), m.rq(names + 16))
        expected = {"weak": (0, 0), "get": (1, 0), "write": (0, MAX), "update": (0, 0)}
        check(guards == expected[tag], (tag, guards))
        calls.append(tag)
        sites.append((tag, m.rq(u.reg_read(SP))))

    def change(u, _kind, addr, n, val, _):
        check(n == 8)
        manager = "container" if addr == mods + 16 else "names"
        v = val & MAX
        op = {(0, 1): "+1", (0, MAX): "-1", (1, 0): "0", (MAX, 0): "0"}[(m.rq(addr), v)]
        calls.append(manager + op)
        sites.append((manager + op, u.reg_read(IP)))

    for p in labels:
        m.uc.hook_add(UC_HOOK_CODE, visit, begin=p, end=p)
    for p in (mods + 16, names + 16):
        m.uc.hook_add(UC_HOOK_MEM_WRITE, change, begin=p, end=p)
    m.uc.ctl_flush_tb()
    client.turn(P + T)
    check(not any(item in locations for item in calls))
    calls.clear()
    sites.clear()
    check(client.turn(N) == "Q0 R60 Q60")
    sequence = (
        ["weak", "container+1"]
        + (["get"] if nested else [])
        + ["container0", "names-1", "write", "names0"]
    )
    start = calls.index("weak")
    data = calls[start : start + len(sequence)]
    check(data == sequence, ("downlink", data, sequence))
    check([x for x in calls if x in locations] == [x for x in sequence if x in locations])
    recv = sites[start : start + len(sequence)]
    calls.clear()
    sites.clear()
    events = tuple(client.step([]))
    # This second phase is the positive control for the very same independent getter.
    start = calls.index("update")
    seq = ["update", "container+1", "get", "container0", "names+1", "names0"]
    check(calls[start : start + len(seq)] == seq, ("row", calls))
    check([x for x in calls if x in locations] == ["update", "get"])
    setup = sites[start : start + len(seq)]
    check([e[2] for e in events if e[0] == "trace" and e[2][0] == "write"] == [("write", "Alex")])
    if path is None:
        check([p for _, p in recv] == [0x3E2AA9, 0x46DF6D, 0x46E0B2, 0x3E2ACB, 0x3E2AF9, 0x3E2AF9])
        check([p for _, p in setup] == [0x4D425F, 0x4C1E7C, 0x4C1E89, 0x4C1E92, 0x4C1F2F, 0x4C2047])
    for group, rows in (("entries", locations.items()), ("downlink", recv), ("setup", setup)):
        print(group, " ".join(f"{tag}@{p:#x}" for tag, p in rows))
    return [op for op in data if op != "get"], calls[start : start + len(seq)]


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", required=True, action="store_true")
    cli.add_argument(
        "--nested",
        type=Path,
        action="append",
        default=[],
        help="player calls the getter from weak lookup",
    )
    cli.add_argument(
        "--direct",
        type=Path,
        action="append",
        default=[],
        help="player has no separate getter in weak lookup",
    )
    args = cli.parse_args()
    if not __debug__ or not args.nested + args.direct:
        cli.error("use at least one player and run without -O")
    images = player_elf_machines(args.nested, args.direct)
    check(all(arch == 62 for arch in images.values()))
    ref = REF_DIR / "game/libgraphwarrust.so"
    check(sha256(ref.read_bytes()).hexdigest() == SHA256)
    print("Linux original", SHA256)
    with patch.object(emu, "SO", str(ref)):
        phases = run(None, False)
        for path in images:
            check(run(path, path in args.nested) == phases)
    print("PASS Linux setup name lookups, nested", len(args.nested), "direct", len(args.direct))


if __name__ == "__main__":
    main()

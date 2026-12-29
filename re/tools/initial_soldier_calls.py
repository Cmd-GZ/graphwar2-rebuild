#!/usr/bin/env python3
"""Locate each NewPlayerRequest and NewBotRequest borrow in a fresh Linux room.

--split requires two separate soldier call sites for both requests.
--loop expects the same location twice for both requests.

Conflict #0 injects a pre-existing state borrow. #1 and #2 simulate a second
borrow outstanding on return from registering the player or first soldier.
#3 holds the queue after registering the second soldier. Stop at the original
panic entry; no unwinding or real socket traffic. These are artificial inputs.
"""

import argparse
import gc
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE

from player_machine import DI, player_elf_machines
from remote_server_lifetime import Room, Trace, duo
from result_authority import LEADER
from result_authority_player import OriginalRoom
from server_connection_oracle import frame

EXPECTED = {
    8: ((169, 47), (171, 31), (172, 31)),
    9: ((186, 51), (188, 35), (189, 35), (190, 33)),
}


class Stopped(Exception):
    pass


class Conflict(Trace):
    case = None

    def gate(self, u, pc, size, enter):
        super().gate(u, pc, size, enter)
        if enter and self.case == 0:
            assert self.state()["GameState"][2] == 0
            self.m.wr(self.m.gsm - 8, struct.pack("<Q", 1))

    def write(self, u, kind, addr, width, value, name):
        super().write(u, kind, addr, width, value, name)
        if (
            self.case == 3
            and self.active
            and addr == self.m.gsm - 8
            and value == 0
            and len(self.calls) == 3
        ):
            assert self.m.rq(self.m.queue + 16) == 0
            self.m.wr(self.m.queue + 16, struct.pack("<Q", 1))

    def on_call(self, u, pc, size, name):
        assert self.active and self.state()["GameState"][2] == -1
        self.calls.append(name)
        if self.case in (1, 2) and self.case == len(self.calls):
            self.m.wr(self.m.gsm - 8, struct.pack("<q", -2))

    def panic(self, u, pc, *_):
        p, n, line, col = struct.unpack("<QQII", self.m.rd(u.reg_read(DI), 24))
        assert self.active and self.m.rd(p, n) == b"src/graphwar_remote_event_handler.rs"
        assert self.m.rq(self.m.queue + 48) == 3 * self.case
        assert self.m.rq(self.m.queue + 72) == 0
        raise Stopped(line, col)


def location(path, names, tag, case):
    m = OriginalRoom(78901) if path is None else Room(path, 78901)
    if path is None:
        names[:] = [m.types[a][0] for _, a, _, _ in m.registry]
    t = Conflict(m, names)
    for tick, (accept, up) in enumerate(list(duo())[:2], 1):
        t.step(tick, accept, up)
    t.calls, t.case = [], case
    methods = ["request_new_player", "add_soldier_to_player", "add_soldier_to_player"]
    for pc, name in zip((0x4739C0, 0x474A10), methods[:2], strict=True):
        if path is not None:
            pc = m.pick("::GraphwarGameStateManager>::" + name)
        m.uc.hook_add(UC_HOOK_CODE, t.on_call, user_data=name, begin=pc, end=pc)
    panic = 0x9252F0 if path is None else m.one("core::cell::panic_already_borrowed")
    m.uc.hook_add(UC_HOOK_CODE, t.panic, begin=panic, end=panic)
    m.uc.ctl_flush_tb()
    data = (
        frame("NewBotRequest", connection_id=89, level=3)
        if tag == 9
        else frame("NewPlayerRequest", connection_id=89)
    )
    try:
        t.step(3, [], {LEADER: data})
    except Stopped as e:
        assert t.tag == tag and t.calls == methods[:case]
        return e.args
    raise AssertionError(("missing borrow conflict", tag, case))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    for key in ("split", "loop"):
        parser.add_argument("--" + key, type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O to retain assertions")
    machines = player_elf_machines(args.split, args.loop)
    if any(arch != 62 for arch in machines.values()):
        parser.error("expected Linux x86-64 players")
    names = []
    for path in [None, *machines]:
        for tag, expected in EXPECTED.items():
            sites = []
            for i in range(len(expected)):
                sites.append(location(path, names, tag, i))
                gc.collect()
            print("original" if path is None else path, tag, sites)
            if path is None:
                assert tuple(sites) == expected
            elif path in args.loop:
                assert sites[1] == sites[2] and len(set(sites)) == len(sites) - 1
            else:
                assert sites[2] == (sites[1][0] + 1, sites[1][1]) and len(set(sites)) == len(sites)
    print(f"PASS: seven artificial borrows per Linux image (original + {len(machines)} players)")


if __name__ == "__main__":
    main()

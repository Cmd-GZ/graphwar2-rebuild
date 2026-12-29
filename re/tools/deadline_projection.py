"""Check set_end_of_turn_tick between its writes and the queued EndOfTurnInfo.

Synthetic typed events and direct setter calls only. --previous expects cached
arguments. --player expects the original queue-time reads. --negative replaces
the stored timer words *during* the exclusive queue borrow in guest memory.
These controls distinguish data sources and do not model a reachable race.
"""

import argparse
import gc
import json
from pathlib import Path
from itertools import product

from linux_oracle import _require as check
from player_machine import DI, SI, DX, IP, player_elf_machines
from turn_lifetime_oracle import turn_room
from turn_removal_order import EmptyClient, Probe, MAX, fn, words
from unicorn import UC_HOOK_CODE, UC_MEM_READ, UC_MEM_WRITE

MASK = (1 << 32) - 1


class Deadline(Probe):
    def __init__(self, m, cached):
        super().__init__(m, 0, cached)
        self.setter = fn(m, 0x463170, "TurnManager", "set_end_of_turn_tick")
        m.uc.hook_add(UC_HOOK_CODE, self.enter, begin=self.setter, end=self.setter)
        self.entries = []
        m.uc.ctl_flush_tb()

    def enter(self, u, pc, size, user):
        self.entries.append((u.reg_read(DI), u.reg_read(SI) & MASK, u.reg_read(DX) & MASK))

    def write(self, u, kind, addr, width, value, item):
        super().write(u, kind, addr, width, value, item)
        if self.phase == "setter" and item[0] == "queue" and value & MAX == MAX:
            check(self.m.u32(self.arc + 16) == 1, "setter lost turn lock")
            check(self.m.rd(self.arc + 56, 8) == words(*self.args), "pre-borrow state")
            if self.replace:
                self.m.wr(self.arc + 56, words(*self.replace))

    def timer(self, u, kind, p, width, value, unused):
        if self.phase != "setter":
            return
        check(self.m.u32(self.arc + 16) == 1, "timer outside turn lock")
        queue = self.m.rq(self.queue + 16)
        if kind == UC_MEM_READ:
            check(queue == MAX, "timer read before queue borrow")
            self.reads.append((p - self.arc, width))
            self.sites.add((hex(u.reg_read(IP)), p - self.arc, width))
        else:
            check(kind == UC_MEM_WRITE and queue == 0, "timer write after queue borrow")
            self.log.append(("write", p - self.arc, width, value & MASK))

    def direct(self, flag, tick, replace=None):
        self.args = flag, tick
        self.entries.clear()
        self.start("setter", replace)
        self.m.invoke(self.setter, self.t, flag, tick)
        check(self.entries == [(self.t, flag, tick)], "setter arguments")
        state = replace or self.args
        check(self.m.rd(self.arc + 56, 8) == words(*state), "post-borrow state")
        reads = [] if self.previous else [(56, 1)] + ([(60, 4)] if state[0] & 255 else [])
        check(self.reads == reads, ("timer reads", self.reads, reads))
        source = self.args if self.previous else state
        payload = source[1] if source[0] & 255 else 0
        kind = 1 if flag & 1 else 5
        expected = [
            ("turn", 1),
            ("write", 56, 4, flag),
            ("write", 60, 4, tick),
            ("queue", MAX),
            ("event", 49, payload, kind),
            ("queue", 0),
            ("turn", 0),
        ]
        check(self.log == expected, ("publication", self.log, expected))
        self.finish("setter", flag, tick, replace)
        self.m.step()
        [raw] = self.m.history[-1]
        check(
            json.loads(raw)
            == {
                "EndOfTurnInfo": {
                    "end_of_turn_tick": payload,
                    "time_mode": "Timer1m" if kind == 1 else "TimerInf",
                }
            },
            ("serialized", raw),
        )
        if replace:
            check(
                (tick if flag & 255 else 0) != (state[1] if state[0] & 255 else 0), "weak control"
            )
            print("control", self.args, state, "->", (payload, kind))


def exercise(machine, cached, negative):
    q = Deadline(machine, cached)
    for tick, kind in product((0, 1, MASK), range(6)):
        q.entries.clear()
        machine.step(49, words(tick, kind))
        flag = int(kind != 5)
        check(q.entries == [(q.t, flag, tick)], ("remote arguments", q.entries))
        check(machine.rd(q.arc + 56, 8) == words(flag, tick), ("remote storage", flag, tick))
        [raw] = machine.history[-1]
        check(
            json.loads(raw)
            == {
                "EndOfTurnInfo": {
                    "end_of_turn_tick": tick if flag else 0,
                    "time_mode": "Timer1m" if flag else "TimerInf",
                }
            },
            ("remote notice", raw),
        )
    for flag, tick in product((0, 1, 2, 3, 255, 256, MASK), (0, 1, MASK)):
        q.direct(flag, tick)
    check(len(q.rows) == 21 and sum(map(len, machine.history)) == 41, "record count")
    normal = list(q.rows), list(machine.history)
    print(hex(q.setter), "18 remote, 21 direct, 41 serialized; reads", sorted(q.sites))
    if negative:
        q.direct(1, 100, (0, 200))
        q.direct(0, 100, (1, 200))
        q.direct(1, 100, (2, 200))
        q.direct(1, 100, (256, 200))
        q.direct(1, 100, (1, 200))
    return normal


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    for role in ("previous", "player"):
        p.add_argument("--" + role, type=Path, nargs="+", action="extend", default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if not (args.player or args.previous):
        p.error("supply at least one --player or --previous")
    check(
        set(player_elf_machines(args.player, args.previous).values()) == {62},
        "Linux x86-64 required",
    )
    reference = exercise(EmptyClient(12281), False, args.negative)
    for role in ("previous", "player"):
        if not getattr(args, role):
            print("SKIP", role)
        for path in getattr(args, role):
            gc.collect()
            print(role, path)
            result = exercise(turn_room(path, 12281), role == "previous", args.negative)
            check(result == reference, ("setter or serialized events", path))


if __name__ == "__main__":
    main()

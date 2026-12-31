#!/usr/bin/env python3
"""Follow seven zero-sized request payloads through the Linux room's stream reader.

Keep the real connection handler, deserializer, event pump and replies. Only the
transport and host services are simulated, as in remote_server_lifetime.
"""
import argparse
import gc
from collections import Counter
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from player_machine import DI, IP, SI, player_elf_machines, rustc_196
from legacy_room import RequestRoom
from remote_server_lifetime import (
    LEADER, OriginalRoom, Trace, duo, frame, frames, normalized,
    repeated, solo, subscriber_maps,
)

REQUESTS = (1, 18, 19, 20, 21, 31, 38)
EXPECTED = {
    repeated: [(89, 1), (89, 1)],
    solo: [(89, t) for t in (18, 19, 21, 20, 38, 31)],
    duo: [(90, t) for t in (19, 21, 18, 20, 31)] + [(89, 31), (89, 38), (90, 38)],
}


class Payload(Trace):
    def __init__(self, m, names, path, previous):
        super().__init__(m, names)
        self.previous = previous
        self.original = path is None
        self.rows = []
        self.locations = set()
        if self.original:
            drops = [0x3E6830]
        else:
            op = "drop_in_place" if rustc_196(path) else "drop_glue"
            separator = "" if m._legacy else "::"
            name = f"core::ptr::{op}{separator}<gw2_rebuild::graphwar_event::GraphwarEvent>"
            drops = [pc for pc, symbol in m.symbols if symbol == name]
            assert drops
        for pc in set(drops):
            m.uc.hook_add(UC_HOOK_CODE, self.drop, begin=pc, end=pc)
        m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.access)
        m.uc.ctl_flush_tb()

    def drop(self, u, pc, *_):
        if self.active and self.tag in REQUESTS and u.reg_read(DI) == self.ptr:
            self.trace.append(("drop", len(self.ops)))

    def access(self, u, kind, addr, size, value, _):
        if (self.active and self.tag in REQUESTS
                and addr < self.ptr + 72 and addr + size > self.ptr):
            assert (kind, addr, size) == (UC_MEM_READ, self.ptr, 8), (self.tag, addr, size)
            pc = u.reg_read(IP)
            if self.original:
                assert pc == 0x3DEE29
            self.locations.add(pc)
            self.trace.append(("read", len(self.ops)))

    def gate(self, u, pc, size, enter):
        super().gate(u, pc, size, enter)
        if enter:
            self.ptr = u.reg_read(SI)
            self.trace = []
        elif self.tag in REQUESTS:
            end = len(self.ops)
            assert end > 0
            expect = [("read", 0)]
            if self.previous:
                expect += [("drop", end), ("read", end)]
            assert self.trace == expect, (self.tag, self.cid, self.trace, expect)
            self.rows.append((self.cid, self.tag, normalized(self.cases[-1])))


def run(path, previous, flow):
    original = OriginalRoom(78901)
    names = [original.types[a][0] for _, a, _, _ in original.registry]
    room = RequestRoom(path, 78901) if path else original
    if path:
        assert subscriber_maps(original) == subscriber_maps(room)
    trace = Payload(room, names, path, previous)
    states = []
    for now, (accepted, messages) in enumerate(flow(), 1):
        events, wire, waiting, rows = trace.step(now, accepted, messages)
        if flow is repeated and now == 3:
            assert wire[LEADER] == frame("TickReply", current_tick=3) * 2
        if flow is duo and now >= 8:
            assert waiting == ([89, 90] if now < 10 else [90] if now == 10 else [])
        states.append((events, wire, waiting, [(r["cid"], r["tag"]) for r in rows]))
    assert [(cid, t) for cid, t, _ in trace.rows] == EXPECTED[flow]
    assert len(trace.locations) == (2 if previous else 1)
    print(flow.__name__, len(trace.rows), "requests", sorted(map(hex, trace.locations)),
          "frames", sum(len(frames(v)) for _, wire, _, _ in states for v in wire.values()),
          "bytes", sum(len(v) for _, wire, _, _ in states for v in wire.values()))
    return states, trace.rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    machines = player_elf_machines(args.player, args.previous)
    if set(machines.values()) != {62}:
        parser.error("supply at least one unstripped Linux x86-64 player")
    expected = {}
    for path in [None, *machines]:
        previous = path in args.previous
        total = Counter()
        for flow in EXPECTED:
            result = run(path, previous, flow)
            if path is None:
                expected[flow] = result
            else:
                assert result == expected[flow], flow.__name__
            total.update(tag for _, tag, _ in result[1])
            gc.collect()
        assert set(total) == set(REQUESTS) and sum(total.values()) == 16
        print("matched", total, "trailing drops", 16 if previous else 0)


if __name__ == "__main__":
    main()

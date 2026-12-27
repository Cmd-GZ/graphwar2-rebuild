#!/usr/bin/env python3
"""Observe when Linux obstacle methods actually fetch coordinates.

A synthetic caller provides mutable guest memory at the second argument.
An emulator hook replaces its first 16 bytes when hashing starts or the
mask lock is acquired. This locates the load, not a valid Rust mutation
during a shared borrow. Results do not determine a Rust parameter type.
"""

import argparse
from pathlib import Path
from hashlib import sha256
from struct import pack, unpack

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from linux_oracle import REF_DIR, LinuxOracle, _require as check
from player_machine import Machine, IP, XMM0

ORIGINAL = REF_DIR / "game/libgraphwarrust.so"
ENTRIES = {
    "queue_destroy_obstacle": (0x3F20F0, 42),
    "destroy_obstacle": (0x3F1B30, 41),
    "add_obstacle": (0x3F17A0, 40),
}
TICK = 379
RADIUS = pack("<d", 0.375)
FIRST = pack("<dd", -3.0, +1.5)
SECOND = pack("<dd", +2.0, -0.5)
LAST = pack("<dd", +1.0, -3.75)


def q(*values):
    return pack(f"<{len(values)}Q", *values)


class Timing(Machine):
    def __init__(self, path):
        super().__init__(path or ORIGINAL, reference=path is None)
        self.entries = {}
        for name, (pc, tag) in ENTRIES.items():
            if path:
                [pc] = [p for p, n in self.symbols if n.endswith((
                    f"::GraphwarObstacleManager::{name}",
                    f"::GraphwarObstacleManager>::{name}",
                ))]
            self.entries[tag] = pc
        self.xy = self.alloc(16)
        self.ctrl = self.alloc(16)
        self.wr(self.ctrl, b"\xff" * 16)
        self.cells = self.alloc(600000)
        self.arc = self.alloc(48)
        self.wr(self.arc, q(1, 1, 0, 600000, self.cells, 600000))
        self.queue, self.storage = self.alloc(88), self.alloc(8 * 72)
        self.wr(self.queue, q(1, 1, 0, 8, self.storage))
        self.m = self.alloc(80)
        self.wr(self.m, q(0, self.queue, 0, self.arc, self.ctrl, 0, 0, 0, 17, 29))
        for pc, n, mode, what in (
            (self.xy, 16, UC_HOOK_MEM_READ, "input"),
            (self.m + 64, 16, UC_HOOK_MEM_READ, "seed"),
            (self.arc + 16, 4, UC_HOOK_MEM_WRITE, "lock"),
            (self.queue + 16, 8, UC_HOOK_MEM_WRITE, "event"),
        ):
            self.uc.hook_add(mode, self.observe, what, begin=pc, end=pc + n - 1)

    def observe(self, u, kind, addr, width, value, what):
        pc = u.reg_read(IP)
        if what == "input":
            self.loads.append((addr - self.xy, width, hex(pc), self.phase, self.ready))
            return
        if what == "lock" and not value:
            return
        if what == "event":
            if value:
                self.ready = True
                if self.swap:
                    self.wr(self.xy, LAST)
            return
        if not self.phase:
            self.phase = what
            self.mark = hex(pc)
            if self.swap:
                self.wr(self.xy, SECOND)

    def run(self, tag, swap, previous, length):
        self.loads, self.phase, self.ready, self.swap = [], None, False, swap
        self.wr(self.xy, FIRST)
        self.wr(self.storage, b"\xa5" * 72)
        self.wr(self.queue + 40, q(0, 0))
        if tag != 42:
            self.wr(self.cells, bytes([255 if tag == 40 else 0]) * 600000)
        self.uc.reg_write(XMM0, int.from_bytes(RADIUS, "little"))
        self.invoke(self.entries[tag], self.m, self.xy, TICK)
        event = self.rd(self.storage, 36)
        check(self.phase == ("seed" if tag == 42 else "lock"), (self.phase, tag))
        check(self.ready and self.rq(self.queue + 16) == 0, "event borrow")
        check(self.rq(self.queue + 48) == 1 and self.u32(self.arc + 16) == 0, "lock or event")
        check(self.rd(self.xy, 16) == (LAST if swap else FIRST), "late replacement")
        # One 16-byte movups is reported as two 8-byte memory reads.
        coverage = []
        for offset, n, pc, phase, ready in self.loads:
            coverage.extend(range(offset, offset + n))
            check(phase == (None if previous else self.phase) and not ready,
                  ("argument read timing", tag, self.mark, self.loads))
        check(sorted(coverage) == list(range(16)), ("argument coverage", tag, self.loads))
        matched = SECOND if swap and not previous else FIRST
        check(event[:32] == q((1 << 63) + tag) + matched + RADIUS, ("event coordinates", tag, event.hex()))
        payload = None
        if tag == 42:
            [slot] = LinuxOracle.buckets(self, self.m + 32, 32)
            key, cap, ptr, count = unpack("<I4xQQQ", self.rd(slot, 32))
            check(event[32:] == pack("<I", TICK) and key == TICK, "queue tick")
            check(count == length and self.blocks[ptr] == (cap * 24, 8), "pending vector")
            payload = self.rd(ptr + 24 * (count - 1), 24)
            check(payload == matched + RADIUS, "pending coordinates")
        else:
            payload = sha256(self.rd(self.cells, 600000)).digest()
        print(tag, "swap" if swap else "fixed", self.phase, self.mark, self.loads)
        return event[:32], payload


def observe(path, previous=False):
    m = Timing(path)
    rows = {}
    for tag in (42, 41, 40):
        for length, swap in enumerate((False, True), 1):
            rows[tag, swap] = m.run(tag, swap, previous, length)
        for off in (0, 1):
            check((rows[tag, True][off] == rows[tag, False][off]) == previous,
                  ("intervention response", tag, off))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[], help="require late coordinate reads")
    parser.add_argument("--previous", type=Path, action="append", default=[], help="require early coordinate reads")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    if any(a.samefile(b) for a in args.player for b in args.previous):
        parser.error("use different current and previous players")
    truth = observe(None)
    for path in args.player:
        check(observe(path) == truth, "current argument timing")
    for path in args.previous:
        rows = observe(path, True)
        for (tag, swap), row in rows.items():
            check(row == truth[tag, False], ("previous argument timing", tag, swap))
    print("6 cases each, reference 1, late players", len(args.player), "early players", len(args.previous))


if __name__ == "__main__":
    main()

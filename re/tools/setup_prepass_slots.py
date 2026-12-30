#!/usr/bin/env python3
"""Distinguish registry reload from reuse in the two setup player/team passes.

Run the receiving client and setup controller offline. The engine is simulated.
Changing a client field during a shared backend borrow is a diagnostic only.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack
from unittest.mock import patch

from linux_oracle import REF_DIR, SHA256, emu
from linux_oracle import _require as check
from player_machine import DI, IP, SP, player_elf_machines
from server_connection_oracle import frame
from setup_receive_order import PID, Burst, D, N, P, T, U
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

# A is the original header. B is a separate read-only view of the same buckets.
# These are the pointers placed in the client at the four lookup instants.
TAPS = ("AAAA", "BBAA", "ABAA", "AAAB")
LOADS = (0x4D3370, 0x4D33FA, 0x4D390A, 0x4D3964)
RETURNS = (0x4D33AD, 0x4D341E, 0x4D392E, 0x4D3988)
PATH = ("Player", "Team", "Player", "Team")


def wanted(tap, reuse):
    events = []
    for i, manager in enumerate(PATH):
        if i == 1 and reuse:
            reg = tap[0]
        else:
            reg = tap[i]
            events.append(("slot", reg))
        events.extend((k, reg) for k in ("R0", "W1", manager, "R1", "W0"))
    return events


class Passes(Burst):
    def __init__(self, path, tap):
        super().__init__(path)
        m = self.m
        self.tap = tap
        self.track = False
        self.field = self.backend + 0x1F8 + 64
        a, b = self.refs[2], m.alloc(72)
        check(m.rq(self.field) == a and m.rq(a + 16) == 0)
        self.regs = {"A": a, "B": b}
        self.tag = {a: "A", b: "B"}
        self.player, self.team = (p + 16 for p in self.refs[3:5])
        for addr, size in [
            (a, 24),
            (b, 24),
            (self.field, 8),
            (self.player, 8),
            (self.team, 8),
        ]:
            m.uc.hook_add(
                UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
                self.watch_slot,
                begin=addr,
                end=addr + size - 1,
            )
        for name, address in (("Player", 0x46A490), ("Team", 0x46B8B0)):
            self.install(
                address,
                f"::get_module::<|::Graphwar{name}Manager>",
                lambda u, name=name: self.on_module_lookup(u, name),
                True,
            )
        m.uc.ctl_flush_tb()

    def point(self, label):
        target = self.regs[label]
        if self.m.rq(self.field) != target:
            self.m.wr(self.field, pack("<Q", target))

    def watch_slot(self, u, op, addr, size, value, _):
        if not self.track:
            return
        m = self.m
        check(size == 8)
        if addr == self.field:
            check(op == UC_MEM_READ)
            self.loads.append(u.reg_read(IP))
            self.seen.append(("slot", self.tag[m.rq(addr)]))
        elif addr in (self.player, self.team):
            # Change the slot after taking the player borrow. Restore it
            # after taking the team borrow, before any row or UI work.
            if op == UC_MEM_READ or value != 1:
                return
            i = len(self.returns)
            check(1 <= i <= 4 and (addr == self.player) == (i % 2 == 1))
            check(self.seen[-1][0] == "W0" and m.rq(self.backend + 16) == 1)
            self.switches.append(i)
            if addr == self.player:
                self.point(self.tap[i])
            else:
                self.point("A")
                if i == 4:
                    self.track = False
        else:
            tag = self.tag[addr - 16]  # neither header's refcounts may change
            mark = f"R{m.rq(addr)}" if op == UC_MEM_READ else f"W{value}"
            self.seen.append((mark, tag))

    def on_module_lookup(self, u, name):
        if not self.track:
            return
        m = self.m
        i = len(self.returns)
        check(name == PATH[i] and m.rq(self.field) == self.regs[self.tap[i]])
        reg = u.reg_read(DI) - 24
        check(m.rq(reg + 16) == 1)
        check(all(m.rq(p + 16) == (p == reg) for p in self.regs.values()))
        check(
            tuple(m.rq(p + 16) for p in (self.backend, self.loader, *self.refs[3:5]))
            == (1, i // 2, i % 2, 0)
        )
        self.seen.append((name, self.tag[reg]))
        self.returns.append(m.rq(u.reg_read(SP)))

    def step(self, events):
        self.seen, self.loads, self.returns, self.switches = [], [], [], []
        a, b = self.regs["A"], self.regs["B"]
        snapshot = self.m.rd(a, 72)
        self.m.wr(b, snapshot)
        self.point(self.tap[0])
        self.track = True
        output = super().step(events)
        check(not self.track and self.switches == [1, 2, 3, 4])
        check(
            self.m.rq(self.field) == a
            and self.m.rd(a, 72) == self.m.rd(b, 72) == snapshot
        )
        check(len(set(self.returns)) == 4 and len(set(self.loads)) == len(self.loads))
        if self.original:
            check(tuple(self.loads) == LOADS and tuple(self.returns) == RETURNS)
        return output


def validate(seen, tap, reuse):
    check(seen == wanted(tap, reuse), (tap, reuse, seen))


def negative(seen, tap, reuse):
    bad = list(seen)
    i = next(i for i, k in enumerate(bad) if k[0] == "Team")
    bad[i] = ("Team", "B" if bad[i][1] == "A" else "A")
    for changed, role in ((seen, not reuse), (bad, reuse), (seen[:-1], reuse)):
        try:
            validate(changed, tap, role)
        except AssertionError:
            continue
        raise AssertionError("wrong access record accepted")


def compare(path, reuse, negatives):
    expected = None
    sites = set()
    labels = []
    for tap in TAPS:
        c = Passes(path, tap)
        frames = []
        for data, teams in (
            (b"", []),
            (P + T + N + frame("RankInfo", entity_id=PID, rank=7), [2]),
            (b"", [2]),
            (U, [1]),
            (b"", [1]),
            (D, []),
        ):
            record = c.display("refresh", data)
            check([team for team, row in record["rows"]] == teams)
            frames.append(record)
            validate(c.seen, tap, reuse)
            if negatives:
                negative(c.seen, tap, reuse)
            sites.add((tuple(c.loads), tuple(c.returns)))
        labels.append("".join(reg for k, reg in c.seen if k in PATH))
        if expected is None:
            expected = frames
        check(frames == expected)
        del c
        gc.collect()
    [(loads, returns)] = sites
    print(
        "loads",
        *[hex(x) for x in loads],
        "returns",
        *[hex(x) for x in returns],
        "receivers",
        *labels,
        flush=True,
    )
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    for name in ("reload", "reuse"):
        parser.add_argument("--" + name, action="append", type=Path, default=[])
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    images = player_elf_machines(args.reload, args.reuse)
    check(all(m == 62 for m in images.values()))
    original = REF_DIR / "game/libgraphwarrust.so"
    check(sha256(original.read_bytes()).hexdigest() == SHA256)
    with patch.object(emu, "SO", str(original)):
        ref = compare(None, False, args.negative)
    for path in images:
        check(compare(path, path in args.reuse, args.negative) == ref, path)
    print(
        "PASS 1 original, reload",
        len(args.reload),
        "reuse",
        len(args.reuse),
        "frames per image",
        len(TAPS) * len(ref),
    )


if __name__ == "__main__":
    main()

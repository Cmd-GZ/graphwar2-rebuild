#!/usr/bin/env python3
"""Check room row retention on lobby clicks and directory changes in Linux guests.

Run the constructor's two stored callbacks and the visible frame path separately.
Godot objects, queue_free and directory contents are synthetic. The guests own
the source selection, row iteration, lookups and removals.
"""

import argparse
from pathlib import Path

from lan_join_pair import NEW, Probe as Rooms
from linux_oracle import LinuxOracle, SHA256
from lobby_control_oracle import SLOTS, words
from lobby_owner import Probe as Lobby, eq, expected_construct, toggle
from plane_state_oracle import GodotCalls
from player_machine import DI, DX, SI, player_elf_machines
from room_list_oracle import GLOBAL, KEY6, pack, room


class Mismatch(AssertionError):
    pass


def expect(label, actual, wanted):
    if actual != wanted:
        raise Mismatch(label, actual, wanted)


class Selections(Lobby):
    def __init__(self, path=None):
        super().__init__(path)
        self.box = self.obj[2]
        m = self.vm
        if self.original:
            eq(m.rq(0x9BAD70), 0x8AEA80)
            m.hook(0x8AEA80, self.queue)
            m.hook(0x4066C0, self.row)
        else:
            Rooms.hook(m, m.pick("::Node>::queue_free"), self.queue)
            sites = {p for p, n in m.symbols if n.endswith("::re_export::Control>>::check_rtti")}
            if not sites:
                raise ValueError("missing Control::check_rtti")
            for pc in sites:
                Rooms.hook(m, pc, self.row)

    def source(self):
        return self.vm.rd(self.box + 104, 1)[0]

    def occupied(self):
        m = self.vm
        slots = [m.rq(b + 32) - 0x1000 for b in LinuxOracle.buckets(m, self.box + 56, 48)]
        eq(m.rq(self.box + 80), len(slots))
        return slots

    def row(self, u):
        eq(self.bound, 2)
        op = self.vm.rd(u.reg_read(SI), u.reg_read(DX))
        self.casts.append((op, self.vm.rd(u.reg_read(DI), 16)))

    def queue(self, u):
        eq(self.bound, 2)
        expect("source before queue", self.source(), self.target)
        pending = self.occupied()
        eq(pending, SLOTS[len(self.removed):])
        slot = pending[0]
        handle = words(0x1000 + slot, 0x2000 + slot)
        eq(self.vm.rd(u.reg_read(DI), 16), handle)
        eq(self.casts, [(b"clone", handle), (b"upcast_ref", handle)])
        self.casts.clear()
        self.removed.append((slot, self.source(), len(pending)))

    def run(self):
        eq(self.construct(2, 0), expected_construct(2, False))
        table = GodotCalls(self.vm).table
        events = []
        for target in (0, 1, 1, 0, 0, 1, 0):
            # Refill even before repeat selections, with slots in both SIMD groups.
            for p, slot in zip(table(self.box + 56, 48, SLOTS), SLOTS, strict=True):
                self.vm.wr(p, words(slot << 16, 0, 0, 0, 0x1000 + slot, 0x2000 + slot))
            old = self.source()
            self.target, self.casts, self.removed = target, [], []
            eq(self.click(target), toggle(target, 2, 5))
            eq(self.casts, [])
            eq(self.occupied(), SLOTS if old == target else [])
            expected = [] if old == target else [
                (slot, target, len(SLOTS) - i) for i, slot in enumerate(SLOTS)
            ]
            eq(self.removed, expected)
            events.append((old, target, self.removed))
        for owner in (2, 0, 1):
            self.drop(owner)
        eq(sum(len(row[2]) for row in events), 36)
        return events


class Directories(Rooms):
    def load(self, u):
        expect("fallback to opposite directory", self.absent, False)
        return super().load(u)

    def queue(self, u):
        handle = self.rq(u.reg_read(DI))
        eq(self.rq(self.backend + 16), 1)
        eq(self.rd(self.box + 104, 1), bytes([self.global_]))
        eq(self.steps, [self.lookup_step])
        # queue_free is called while the exact row is still occupied.
        (p,) = self.buckets(self.box + 56, 48)
        eq(self.rq(self.box + 80), 1)
        eq(self.rd(p, 32).hex(), self.lookup_step[2])
        eq(self.rd(p + 32, 16), self.rd(u.reg_read(DI), 16))
        self.steps.append(["free", handle])

    def run(self):
        self.branch_hook(0x8AEA80, "::Node>::queue_free", self.queue)
        local, broker = room(), room(KEY6, "Global", GLOBAL)
        for glob, label, row in [(False, "lan", local), (True, "global", broker)]:
            self.global_, self.absent = glob, False
            key = pack(row["key"]).hex()
            self.lookup_step = ["lookup", label, key]
            self.frame("present", local, broker, glob)
            _, steps, initial = self.events[-1]
            (entry,) = initial
            handle, seen_key = entry
            eq(seen_key, key)
            eq(steps[-1], self.lookup_step)

            # The opposite directory stays populated throughout both transitions.
            self.absent = True
            self.frame("opposite only", local if glob else None, None if glob else broker, glob)
            eq(self.events[-1][1:], ([], initial))

            self.absent = False
            self.frame("empty", local if glob else {}, {} if glob else broker, glob)
            expect("queue on empty", self.events[-1][1:], ([self.lookup_step, ["free", handle]], []))
        self.close()
        self.finish()
        eq(self.order, NEW)
        eq(len(self.events), 6)
        return self.events


def negative():
    # Change one instruction in a fresh private guest for each control.
    for probe, pc, before, after, label in [
        (Selections, 0x3EF84B, "c6476801", "c6476800", "source before queue"),
        (Directories, 0x4F9403, "0f84d5290000", "0f8445000000", "fallback to opposite directory"),
        (Directories, 0x444D4A, "ff1520605700", "909090909090", "queue on empty"),
    ]:
        guest = probe()
        m = guest.vm if probe is Selections else guest
        old, new = bytes.fromhex(before), bytes.fromhex(after)
        eq(len(old), len(new))
        eq(m.rd(pc, len(old)), old)
        m.wr(pc, new)
        try:
            guest.run()
        except Mismatch as exc:
            eq(exc.args[0], label)
            print(f"negative {pc:#x} detected: {label}")
        else:
            raise AssertionError(f"undetected guest edit at {pc:#x}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("use Python without -O for imported oracle assertions")
    for path, machine in player_elf_machines(args.player).items():
        if machine != 62:
            parser.error(f"expected a Linux x86-64 player: {path}")
    print("original Linux", SHA256)
    clicks, frames = Selections().run(), Directories().run()
    if args.trace:
        for part in (clicks, frames):
            for event in part:
                print(event)
    print("reference: 7 selections, 36 queue_free calls, 6 directory frames, 2 stale removals")
    for path in args.player:
        eq(Selections(path).run(), clicks)
        print(f"{path}: selections matched")
        for guest in Directories.players(path):
            eq(guest.run(), frames)
            print(f"{path}: directory frames matched, drop={guest.drop:#x}")
    if args.negative:
        negative()


if __name__ == "__main__":
    main()

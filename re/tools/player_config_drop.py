#!/usr/bin/env python3
"""Trace normal Linux drops of synthetic player profiles in three ownership contexts."""

import argparse
import gc
from pathlib import Path
from struct import unpack

from campaign_guest import values, words
from linux_oracle import SHA256, _require as check
from player_config_lifetime import Profile, select
from player_machine import DI, DX, SI, player_elf_machines

FIELDS = ("name", "saved_skin", "saved_face", "saved_hat", "skin", "face", "hat")
CONFIG = "gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig"
BACKEND = "gw2_rebuild::graphwar_backend::GraphwarBackend"
RC = "alloc::rc::RcInner<core::cell::RefCell<{}>>"
LOADED = ["test", "cyan", "round", "crown", "cyan", "round", "crown"]
DISTINCT = ["test", "pink", "stars", "helmet", "cyan", "round", "crown"]


def entries(m, original):
    if original:
        plain, inner, backend = 0x41A510, 0x3B8240, 0x3B7DD0
        check(m.rq(0x9BA5A0) == 0x528070, "allocator relocation")
    else:

        def glue(name):
            matches = {
                p
                for p, n in m.symbols
                if n
                in {
                    f"core::ptr::{kind}<{name}>"
                    for kind in ("drop_glue::", "drop_in_place::", "drop_in_place")
                }
            }
            check(len(matches) == 1, (name, matches))
            return matches.pop()

        plain, inner, backend = map(
            glue, (CONFIG, RC.format(CONFIG), RC.format(BACKEND))
        )

    # Backend RcInner+0x1e8 = Rc header 24 + field 0x1d0.
    # Identify the monomorphization even in legacy symbols lacking the type.
    pattern = bytes.fromhex("488b83e8010000 48ff08 750d 488dbbe8010000 ff15")
    block = m.rd(backend, 0x200)
    check(block.count(pattern) == 1, "expected one backend config release")
    after = backend + block.index(pattern) + len(pattern) + 4
    slot = after + unpack("<i", m.rd(after - 4, 4))[0]
    slow = m.rq(slot)
    if original:
        check((slot, slow) == (0x9BA7B0, 0x525BD0), "Rc drop relocation")
    else:
        names = {n for p, n in m.symbols if p == slow}
        typed = f"<alloc::rc::Rc<core::cell::RefCell<{CONFIG}>>>::drop_slow"
        check(
            names & {typed, "alloc::rc::Rc<T,A>::drop_slow"}, ("Rc drop target", names)
        )
        check(m.relative_slots.get(slot) == slow, "unrelocated target")
    check(len({plain, inner, slow}) == 3, "aliased config drops")
    return plain, inner, slow


class Probe(Profile):
    sequence = None

    def state(self):
        result = super().state()
        # Profile.run checks every other allocation, then forgets these owned buffers.
        self.owned = self.blocks.copy()
        return result

    def dealloc(self, u):
        if self.sequence is None:
            return super().dealloc(u)
        p, n, align = values(u, DI, SI, DX)
        if align == 8:
            check(self.vm.rd(p, 24) == words(0, 0, 0), "Rc counts at final release")
        self.release(p, n, align)
        self.sequence.append((p, n, align))

    def prepare(self, case):
        if case == "loaded":
            self.run(
                file="name: test\nskin: cyan\nface: round\nhat: crown\nmuted: true\n"
            )
            self.blocks.update(self.owned)
            fields = LOADED
        else:
            fields = {
                "distinct": DISTINCT,
                "sparse": ["", "pink", "", "helmet", "", "round", ""],
                "empty": [""] * 7,
                "reserved": [""] * 7,
            }[case]
            initial = dict(
                name=fields[0],
                saved=fields[1:4],
                active=fields[4:],
                counter=51,
                unlocked=True,
                muted=False,
            )
            out = self.run(initial=initial)
            want = "name: {}\nskin: {}\nface: {}\nhat: {}\nmuted: false\n".format(
                *fields[:4]
            )
            check(select(out, "store") == [("store", want, True)], "saved field order")
            self.blocks.update(self.owned)
        if case == "reserved":
            # A zero-length String can still own storage.
            self.vm.wr(self.config + 3 * 24, words(41, self.make(41, 1), 0))
        values = []
        for i, field in enumerate(FIELDS):
            addr = self.config + i * 24
            p, text = self.unpack(addr)
            check(text == fields[i], (field, text))
            if capacity := self.vm.rq(addr):
                values.append((p, capacity, 1))
        check(len(values) == len(self.blocks), "shared string allocation")
        return values

    def run_drop(self, case, entry, weak):
        expected = self.prepare(case)
        m = self.vm
        arg = self.config
        remaining = {}
        if weak is not None:
            rc = m.alloc(200, 8)
            m.wr(rc, words(0, weak or 1, 0) + m.rd(self.config, 176))
            arg = rc
            if weak:
                self.blocks[rc] = (200, 8)
                arg = m.alloc(8)
                m.wr(arg, words(rc))
                if weak == 1:
                    expected.append((rc, 200, 8))
                else:
                    remaining[rc] = (200, 8)
        self.sequence = []
        m.invoke(entry, arg)
        check(self.sequence == expected, (case, weak, self.sequence, expected))
        check(self.blocks == remaining, ("live blocks", self.blocks))
        if weak in (0, 2):
            check(m.rd(rc, 24) == words(0, 1, 0), "Rc counts")
        self.blocks.clear()
        self.sequence = None
        return len(expected)


def suite(path):
    probe = Probe(path)
    plain, inner, slow = entries(probe.vm, path is None)
    n = 0
    for entry, weak in ((plain, None), (inner, 0), (slow, 1), (slow, 2)):
        for case in ("loaded", "distinct", "sparse", "empty", "reserved"):
            n += probe.run_drop(case, entry, weak)
    check(n == 77, n)
    print(
        f"PASS plain={plain:#x} inner={inner:#x} slow={slow:#x}, 20 trials, {n} frees"
    )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, required=True, action="append")
    args = p.parse_args()
    check(__debug__, "run without -O")
    check(
        set(player_elf_machines(args.player).values()) == {62},
        "expected Linux x86-64 players",
    )
    print("Linux original", SHA256)
    for path in (None, *args.player):
        suite(path)
        gc.collect()


if __name__ == "__main__":
    main()

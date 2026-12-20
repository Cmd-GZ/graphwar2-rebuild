#!/usr/bin/env python3
"""Linux fire_functions and execute_results: lookups, live borrows and events.

A full original server container starts in WaitingForFunctions. Direct calls
hold #7 exclusively just as in the real dispatch loop. A separate synthetic
clock test distinguishes a lookup per result from a single cached tick.
"""
import gc
import struct

from linux_oracle import ROOT, fixture_mode, jsonl
from room_cycle_oracle import HIGH, Room, words
from unicorn.x86_const import UC_X86_REG_RAX as AX

OUT = ROOT / "fixtures/result_scope.jsonl"
FIRE, EXECUTE = 0x470eb0, 0x472470
# Return sites of get_module_wk specializations, checked against live Rc pointers.
LOOKUPS = {
    0x470fbf: 13, 0x470fd5: 15,
    0x47109a: 6, 0x4710e6: 10, 0x471132: 8,
    0x471411: 12, 0x4715a2: 6, 0x471608: 11, 0x47166a: 13, 0x4716cd: 8,
    0x471730: 10, 0x471796: 15, 0x471a35: 8,
    0x4724a4: 1, 0x472832: 1, 0x472889: 8, 0x4728e6: 14,
    0x472a5d: 1, 0x472a90: 11, 0x472aec: 6, 0x472b5c: 17, 0x472b74: 14,
    0x472c8f: 1, 0x472cca: 12,
}
SITES = {
    FIRE: "fire", 0x470f06: "calculating", 0x470f8a: "submit",
    0x471014: "turn", 0x4710d9: "position", 0x47111f: "team",
    0x471173: "read", 0x4712db: "correct", 0x471319: "normal",
    0x471270: "ode", 0x471825: "solve", 0x471a88: "points",
    EXECUTE: "execute", 0x47248e: "clear", 0x4726f7: "trigger",
    0x4728c9: "activate", 0x4729d6: "explosion",
    0x472ad8: "death", 0x472b2d: "locate", 0x472e4d: "death_effect",
    0x472d19: "crater",
}


class Probe(Room):
    def observe(self, uc, pc):
        borrowed = []
        for slot, module in enumerate(self.managers[1:], 1):
            count = self.rq(module-8)
            if count:
                assert count in (1, 2**64-1), (slot, count)
                borrowed.append(-slot if count != 1 else slot)
        assert -7 in borrowed
        borrowed.remove(-7)
        if pc in LOOKUPS:
            step = LOOKUPS[pc]
            assert uc.reg_read(AX)+24 == self.managers[step]
            if step == 1 and self.vary:
                self.wr(self.tick+64, words(200+self.reads))
                self.reads += 1
        else:
            step = SITES[pc]
        self.visits.append([step, borrowed])
        if step == "solve":
            assert not self.rq(self.gsm+88)
        if step == "points":
            assert self.rq(self.gsm+64) > 0
        if pc in (0x472832, 0x472a5d, 0x472c8f):
            assert self.rq(self.gsm+48) == self.rq(self.gsm+64) == 0

    def direct(self, entry, held=(), vary=False):
        self.visits, self.vary, self.reads = [], vary, 0
        for pc in SITES.keys() | LOOKUPS.keys():
            self.trace(pc, self.observe)
        for slot in (7, *held):
            module = self.managers[slot]
            assert not self.rq(module-8)
            self.wq(module-8, 2**64-1)
        self.invoke_sparse(entry, self.gsm)
        for slot in (7, *held):
            module = self.managers[slot]
            assert self.rq(module-8) == 2**64-1
            self.wq(module-8, 0)
        if vary:
            assert self.reads == 8
        after = self.snapshot_room()
        stream = self.step()["stream"]
        return dict(held=held, visits=self.visits, stream=stream,
                    phase=after["phase"], triggers=after["triggers"], sync=after["sync"],
                    results=after["shots"], waiting=after["pending"])

    def install_results(self, mode):
        self.step(26, struct.pack("<dddI", 3., -4., .5, 501))
        empty = struct.pack("<QQQI4x", 0, 8, 0, 71)
        obstacle = struct.pack("<QddII", HIGH, 3., 4., 71, 62)

        def hit(sid, index):
            return struct.pack("<QII16x", HIGH+1, sid, index)

        miss = struct.pack("<QdII8x", HIGH+2, 0.75, 71, 74)
        count = struct.pack("<QII16x", HIGH+3, 71, 1)
        xy = self.alloc(30*16)
        self.wr(xy, struct.pack("<dd", 1.25, -2.75)*30)
        path = struct.pack("<QQQI4x", 30, xy, 30, 71)
        cases = {
            "all": [miss, empty, struct.pack("<QQQI4x", 0, 8, 0, 99), hit(999, 91),
                    hit(501, 58), hit(74, 150), obstacle, count, path],
            "empty_path": [empty],
            "no_position": [hit(999, 91)],
            "no_effect": [hit(501, 58)],
            "wall": [obstacle],
            "ignored": [miss, count],
        }
        items = cases[mode]
        assert not self.rq(self.gsm+64)
        mem = self.alloc(len(items)*32)
        self.wr(mem, b"".join(items))
        self.wr(self.gsm+48, struct.pack("<3Q", len(items), mem, len(items)))


def cases():
    for name, both, ode, omit in [
        ("single", False, False, False), ("paired", True, True, False),
        ("no_text", False, False, False), ("no_team", False, False, False),
        ("missing_normal", False, False, True), ("missing_ode", False, True, True),
    ]:
        orders = set()
        for seed in ([77, 1] if both else [77]):
            gc.collect()
            room = Probe(False, ode, 0., 0., 120, omit, both=both, seed=seed)
            orders.add(tuple(room.initial["pending"]))
            if name == "no_team":
                room.step(25, words(71))
            if name != "no_text":
                room.client_request(11, 34, room.string("0")+words(70))
            if both:
                room.client_request(12, 34, room.string("1")+words(73))
            yield dict(name=name, order=room.initial["pending"], **room.direct(FIRE, (14, 17)))
        if both:
            assert orders == {(71, 74), (74, 71)}
    for name, held in [
        ("all", ()), ("varying", ()), ("empty_path", (6, 11, 12, 14, 17)),
        ("no_position", (8, 12, 14, 17)), ("no_effect", (8, 12, 14)),
        ("wall", (6, 8, 11, 14, 17)), ("ignored", (6, 8, 11, 12, 14, 17)),
    ]:
        gc.collect()
        room = Probe(False, False, 0., 0., 120)
        room.client_request(11, 34, room.string("0")+words(70))
        room.install_results("all" if name == "varying" else name)
        yield dict(name=name, order=room.initial["pending"], **room.direct(EXECUTE, held, vary=name == "varying"))


if __name__ == "__main__":
    write = fixture_mode(__doc__)
    jsonl(OUT, list(cases()), write)

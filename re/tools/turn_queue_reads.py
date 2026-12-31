"""Observe queue loads without replacing the handle in the Linux guest.

Run both original room callers and compare roster cases for each supplied build.
Use turn_next_linux.py --queue-probe separately for the artificial replacement.
"""

import argparse
from collections import Counter
import gc
from hashlib import sha256
import json
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from player_machine import DI, SI, SP, IP, player_elf_machines, rustc_196
from shot_owner_route import Run, sites, REF_DIR, SHA256, emu
from turn_next_linux import ElfView, LINUX
from turn_lifetime_oracle import EmptyClient, turn_room, run, compare, ROOT

ENTRY = 0x463DA0
AFTER = (0x47026B, 0x475DBA)
WAIT = (0x47027C, 0x475DC6)
LIFE = 0x454950
ENQUEUE = 0x3D3530
WRITER = (1 << 64) - 1


class Traced(Run):
    def tick(self, n, *args):
        if n == 1:
            s = self.s
            self.q = s.rq(s.turn + 8)
            assert self.q == s.queue
            self.a = s.rq(s.turn + 24)
            self.life = s.managers[11]
            self.la = s.rq(self.life + 16)
            self.active = None
            self.wait = None
            self.locks = []
            self.rows_read = []
            self.spans = []
            self.tags = []
            for pc in (ENTRY, *AFTER, *WAIT, LIFE, ENQUEUE):
                s.uc.hook_add(UC_HOOK_CODE, self.edge, begin=pc, end=pc)
            s.uc.hook_add(
                UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
                self.handle,
                begin=s.turn + 8,
                end=s.turn + 15,
            )
            s.uc.hook_add(
                UC_HOOK_MEM_WRITE, self.borrow, begin=s.turn - 8, end=s.turn - 1
            )
            for addr in (self.a + 16, self.la + 16):
                s.uc.hook_add(UC_HOOK_MEM_WRITE, self.lock, begin=addr, end=addr + 3)
            s.uc.ctl_flush_tb()
        super().tick(n, *args)
        assert self.active is None and self.wait is None
        assert self.s.rq(self.s.turn + 8) == self.q

    def lock(self, u, typ, addr, size, value, _):
        if self.active is not None and self.s.u32(addr) != value:
            assert size == 4
            self.locks.append(("T" if addr == self.a + 16 else "L", value))

    def borrow(self, u, typ, addr, size, value, _):
        assert self.active is None, (
            "turn borrow changed",
            hex(u.reg_read(IP)),
            addr,
            value,
        )

    def handle(self, u, typ, addr, size, value, _):
        assert typ == UC_MEM_READ, ("turn queue changed", hex(u.reg_read(IP)))
        if self.active is not None:
            assert addr == self.s.turn + 8 and size == 8
            self.rows_read.append(u.reg_read(IP) - ENTRY)

    def edge(self, u, pc, size, _):
        s = self.s
        if pc == ENTRY:
            assert self.active is None and self.wait is None
            assert u.reg_read(DI) == s.turn
            self.active = AFTER.index(s.rq(u.reg_read(SP)))
            self.n = s.rq(self.q + 48)
            self.callback = []
            self.rows_read.clear()
            self.locks.clear()
            self.tags.clear()
        elif pc in WAIT:
            assert self.wait == WAIT.index(pc)
            assert s.rq(s.turn - 8) == 0 and s.rq(s.turn + 8) == self.q
            self.wait = None
        if self.active is None:
            return
        assert s.rq(s.turn - 8) == WRITER and s.rq(s.turn + 8) == self.q
        if pc == LIFE:
            assert s.u32(self.a + 16) == 1
            assert s.u32(self.la + 16) == 0
            assert u.reg_read(DI) == self.life and s.rq(self.life - 8) == 1
            assert s.rq(self.q + 16) == 0
            self.callback.append(u.reg_read(SI) & 0xFFFFFFFF)
        elif pc == ENQUEUE:
            tag = s.rq(u.reg_read(SI)) ^ (1 << 63)
            assert tag in (43, 49)
            assert u.reg_read(DI) == self.q + 24 and s.rq(self.q + 16) == WRITER
            assert s.rq(self.q + 48) == self.n + len(self.tags)
            assert s.u32(self.a + 16) == 1 and s.u32(self.la + 16) == 0
            assert s.rq(self.life - 8) == int(
                tag == 43 and s.u32(u.reg_read(SI) + 12) != 0
            )
            self.tags.append(tag)
        elif pc in AFTER:
            assert self.active == AFTER.index(pc)
            assert self.tags == [43, 43, 49]
            assert s.rq(self.q + 48) == self.n + len(self.tags)
            assert s.rq(self.q + 16) == s.rq(self.life - 8) == 0
            assert s.u32(self.a + 16) == s.u32(self.la + 16) == 0
            assert self.rows_read == [0xDD, 0x78A], list(map(hex, self.rows_read))
            assert self.locks == [("T", 1)] + [("L", 1), ("L", 0)] * len(
                self.callback
            ) + [("T", 0), ("T", 1), ("T", 0)], self.locks
            self.spans.append(self.active)
            print(
                hex(pc - 5),
                "soldiers",
                self.callback,
                "turn+8 reads",
                list(map(hex, self.rows_read)),
                "queue",
                self.n,
                "->",
                s.rq(self.q + 48),
                "tags",
                self.tags,
                "locks",
                "".join(f"{t}{v}" for t, v in self.locks),
            )
            self.wait, self.active = self.active, None


def rooms():
    path = REF_DIR / "game/libgraphwarrust.so"
    assert sha256(path.read_bytes()).hexdigest() == SHA256
    emu.SO = str(path)
    sites(path)
    for rematch in (False, True):
        room = Traced()
        room.submit(rematch)
        assert room.spans == [0, int(not rematch)]
    print("PASS two offline server flows, three openings and one end-turn callback")


def read(v, row):
    m = EmptyClient(12281) if v.ref else turn_room(v.path, 12281)
    turn = m.managers[13]
    q = m.queue
    assert m.rq(turn + 8) == q
    reads = []

    def verify(u, typ, addr, size, value, _):
        assert typ == UC_MEM_READ, ("field overwritten", addr, value)
        at = u.reg_read(IP) - v.base
        if 0 <= at < len(v.norm):
            assert addr == turn + 8 and size == 8 and m.rq(turn + 8) == q
            assert m.u32(m.rq(turn + 24) + 16) == 1
            reads[-1].append(at)

    def enter(u, pc, size, _):
        assert u.reg_read(DI) == turn and m.rq(turn + 8) == q
        reads.append([])

    m.uc.hook_add(UC_HOOK_CODE, enter, begin=v.base, end=v.base)
    m.uc.hook_add(
        UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, verify, begin=turn + 8, end=turn + 15
    )
    m.uc.ctl_flush_tb()
    trial = run(m, row)
    assert len(reads) == len(row["steps"]) == 6
    assert m.rq(turn + 8) == q
    return trial, reads


def expected(v, mode, step):
    announcements = step["events"][:-1]
    assert step["events"][-1][0] == 49
    assert all(tag == 43 for tag, _, _ in announcements)
    shape = len(v.norm)
    later = shape == 3094
    if mode == 0:
        assert len(announcements) <= 1
        reads = [0x5DA if later else 0x5F8] * len(announcements)
    elif later:
        reads = [0x2A5 if sid else 0x251 for _, _, sid in announcements]
    else:
        reads = [0xDD if v.ref else 0xDB] if announcements else []
    timer = (0x77A, 0x849) if later else (0x78A, 0x85E)
    return reads + [timer[step["time"] == 5]]


DIGEST = {
    3126: "e7c711a8ee8a42827fb9b26f14f93a82d6ad7ce13e72f9fe26b3710615fc9330",
    3120: "c756067140a80076df28809ecd7ff323b2d5458feac83a010446db1d63b107c7",
    3094: "5f3580a5bc5f1bd9e735890c43b240fd61fb73e027ea29d1c31dcbf8f70284bc",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", action="append", required=True, type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires Python assertions")
    assert set(player_elf_machines(args.player).values()) == {62}
    assert all(rustc_196(p) for p in args.player)
    refs = [ElfView(p) for p in (LINUX, *args.player)]
    assert len({v.path.resolve() for v in refs}) == len(refs)
    for v in refs:
        assert (len(v.norm) == 3126) == v.ref
        assert sha256(v.norm).hexdigest() == DIGEST[len(v.norm)]
        print(v.path.name, hex(v.base), len(v.norm), sha256(v.norm).hexdigest())
    rooms()
    samples = [
        r
        for r in map(
            json.loads,
            (ROOT / "fixtures/turn_manager_truth.jsonl").read_text().splitlines(),
        )
        if "steps" in r
    ]
    assert len(samples) == 20
    offsets = [Counter() for _ in refs]
    states = [Counter() for _ in refs]
    affected = [Counter() for _ in refs]
    for row in samples:
        ref = None
        for i, v in enumerate(refs):
            trial, reads = read(v, row)
            if v.ref:
                ref = trial
            else:
                compare(trial, ref, False)
            for n, (rr, t) in enumerate(zip(reads, row["steps"], strict=True)):
                assert rr == expected(v, row["mode"], t), (v.path, row["case"], n, rr)
                delta = len(rr) - len(expected(refs[0], row["mode"], t))
                if delta:
                    assert row["mode"] and delta > 0
                    affected[i].update(rounds=1, extra=delta)
                offsets[i].update((row["mode"], hex(x)) for x in rr)
                states[i][row["mode"], len(rr), len(t["events"])] += 1
            gc.collect()
    for v, off, st, ex in zip(refs, offsets, states, affected, strict=True):
        assert sum(st.values()) == 120
        assert ex == ({"rounds": 38, "extra": 70} if len(v.norm) == 3094 else {})
        print(v.path.name, "relative to original", dict(ex))
        print(v.path.name, "reads", sorted(off.items()))
        print(v.path.name, "(mode,read_count,event_count)", sorted(st.items()))
    print("Matched roster and announcement fields. Read counts checked separately.")


if __name__ == "__main__":
    main()

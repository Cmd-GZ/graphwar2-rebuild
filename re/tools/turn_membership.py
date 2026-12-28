#!/usr/bin/env python3
"""Exercise is_on_turn and both real getters in Linux and Android ELFs.

The synthetic Arc holds a seeded table, not a live room. Tracking only
is_on_turn's reads separates the scan from construction of the full Vec.
"""

import argparse
from collections import Counter
import gc
from hashlib import sha256
from pathlib import Path
import struct
import subprocess

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn import arm64_const as a
from crossarch_emu import A64
from linux_oracle import LinuxOracle, REF_DIR, _require as check
from manager_callbacks import seed_map
from module_container_oracle import AndroidOracle
from player_machine import DI, SI, DX, IP, SP, Machine, player_elf_machines
from turn_lists import vector

TARGETS = ("is_on_turn", "get_current_turn_soldiers", "get_current_turn_players")
LINUX = REF_DIR / "game/libgraphwarrust.so"
ANDROID = REF_DIR / "steam/android-2.0.60/libgraphwarrust.so"


class Arm(A64):
    invoke = AndroidOracle.invoke


def methods(path, original, arm):
    if original and not arm:
        return 0x462B50, 183, 0x463460, 0x463340, 0x528070
    lines = subprocess.check_output(
        ["nm", "-S", "-C", "--defined-only", path], text=True
    )
    owner = ("GraphwarTurnManager::", "GraphwarTurnManager>::")

    def symbol(end):
        [row] = [s.split() for s in lines.splitlines() if s.endswith(end)]
        return int(row[0], 16), int(row[1], 16)

    (entry, size), (soldiers, _), (players, _) = [
        symbol(tuple(o + n for o in owner)) for n in TARGETS
    ]
    if original:
        check((entry, size, soldiers, players) == (0x499FE4, 196, 0x49AA78, 0x49A918))
    return entry, size, soldiers, players, symbol("__rustc::__rust_dealloc")[0]


def cases():
    for n in (0, 1, 8, 15, 16, 17, 26):
        yield n, False
    yield 17, True


def table(linux, m, n, empty):
    turn, arc = m.alloc(32), m.alloc(120)
    m.wr(turn + 24, struct.pack("<Q", arc))
    m.wr(arc, struct.pack("<3Q", 1, 1, 0))
    pids = list(range(101, 101 + n))
    m.wr(arc + 24, vector(m, pids))
    roster = {
        pid: [] if empty and pid % 2 else [1000 + pid, 2000 + pid] for pid in pids
    }
    entries = {
        pid: struct.pack("<II", pid, 0)
        + vector(m, ids)
        + struct.pack("<Q", int(bool(ids)))
        for pid, ids in roster.items()
    }
    seed_map(linux, m, arc + 64, 40, entries)
    keys = [
        struct.unpack("<I", m.rd(b, 4))[0] for b in LinuxOracle.buckets(m, arc + 64, 40)
    ]
    check(len(keys) == n and set(keys) == set(pids))
    for mode in (0, 1):
        m.wr(arc + 112, bytes([mode]))
        players = keys if mode else pids[:1]
        soldiers = [roster[k][-1] for k in players if roster[k]]
        yield turn, arc, (soldiers, players)


class Membership:
    def __init__(self, path, role, arm):
        original = role == "original"
        self.arm = arm
        if arm:
            self.m = AndroidOracle() if original else Arm(path)
        else:
            self.m = Machine(path, reference=original)
        self.entry, size, s, p, free = methods(path, original, arm)
        self.last = self.entry + size - 1
        self.reg = a.UC_ARM64_REG_PC if arm else IP
        self.stats = Counter()
        self.samples = []
        self.offsets = set()
        self.loads = set()
        self.sites = set()
        print(
            role,
            "ARM64" if arm else "x86_64",
            sha256(path.read_bytes()).hexdigest(),
            hex(self.entry),
            size,
            flush=True,
        )
        u = self.m.uc
        for i, pc in enumerate((s, p)):
            u.hook_add(UC_HOOK_CODE, self.get, i, begin=pc, end=pc)
        u.hook_add(UC_HOOK_CODE, self.ret, begin=self.entry, end=self.last)
        u.hook_add(UC_HOOK_MEM_READ, self.read)
        if arm:
            u.hook_add(UC_HOOK_CODE, self.release, begin=free, end=free)
        else:
            base = self.m.hooks[free]

            def log(u):
                self.release(u)
                return base(u)

            self.m.hooks[free] = log

    def get(self, u, pc, size, i):
        check(
            self.wait is None and self.active is None and i == len(self.seq),
            ("get", i, self.seq),
        )
        if self.arm:
            addr = u.reg_read(a.UC_ARM64_REG_X8)
            check(u.reg_read(a.UC_ARM64_REG_X0) == self.turn)
            ret = u.reg_read(a.UC_ARM64_REG_LR)
            frame = u.reg_read(a.UC_ARM64_REG_SP)
        else:
            addr = u.reg_read(DI)
            check(u.reg_read(SI) == self.turn)
            sp = u.reg_read(SP)
            ret = self.m.rq(sp)
            frame = sp + 8
        self.offsets.add((i, addr - frame))
        check(self.entry <= ret <= self.last, ("unexpected caller", hex(ret)))
        self.wait = (ret, i, addr)

    def ret(self, u, pc, size, _):
        if not self.wait:
            return
        ret, i, addr = self.wait
        check(pc == ret)
        self.wait = None
        cap, ptr, n = struct.unpack("<3Q", self.m.rd(addr, 24))
        check(n == len(self.ids[i]) <= cap <= 64)
        check(not n or self.m.rd(ptr, n * 4) == struct.pack(f"<{n}I", *self.ids[i]))
        self.seq.append([])
        if cap:
            self.active = (ptr, cap * 4, n * 4)

    def release(self, u, *_):
        args = (
            (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2)
            if self.arm
            else (DI, SI, DX)
        )
        ptr, n, align = [u.reg_read(i) for i in args]
        if self.active:
            check((ptr, n, align) == (*self.active[:2], 4), "wrong release")
            self.active = None

    def read(self, u, kind, ptr, size, val, _):
        if not self.active:
            return
        low, cap, used = self.active
        if low <= ptr < low + cap:
            pc = u.reg_read(self.reg)
            check(self.entry <= pc <= self.last, ("foreign read", hex(pc)))
            offset = ptr - low
            check(
                not offset % 4 and not size % 4 and offset + size <= used,
                ("bad read", offset, size, used),
            )
            self.loads.add(size)
            self.sites.add(pc)
            self.seq[-1].extend(range(offset // 4, (offset + size) // 4))

    def run(self, turn, arc, ids, target):
        self.turn, self.ids = turn, ids
        self.seq = []
        self.wait = self.active = None
        before = self.m.rd(arc, 120)
        result = self.m.invoke(self.entry, turn, target) & 255
        check(
            self.wait is None and self.active is None and self.m.rd(arc, 120) == before
        )
        check(
            result == int(any(target in lst for lst in ids)),
            ("wrong result", result, ids, target),
        )
        check(
            len(self.seq) == (1 if target in ids[0] else 2),
            ("query order", target, self.seq),
        )
        if not self.arm:
            check(not self.m.blocks, "temporary vector leaked")
        self.stats["calls"] += 1
        for i, row in enumerate(self.seq):
            n = len(ids[i])
            needed = ids[i].index(target) + 1 if target in ids[i] else n
            check(
                needed <= len(row) <= n and row == list(range(len(row))),
                ("bad scan", n, needed, row),
            )
            self.samples.append((n, needed, len(row)))
            self.stats["words"] += len(row)
            self.stats["excess"] += len(row) - needed
            self.stats["longer"] += int(len(row) > needed)
            if n == 16 and needed == 1:
                self.stats["hit_first_" + str(i)] = len(row)

    def check(self, previous):
        check(self.stats["calls"] == 236)
        for n, needed, actual in self.samples:
            # In this corpus only one full 16-word group fits in a list.
            want = 16 if previous and n >= 16 and needed <= 16 else needed
            check(actual == want, ("read prefix length", n, needed, actual, want))
        for i in range(2):
            check(
                self.stats["hit_first_" + str(i)] == (16 if previous else 1),
                ("first hit", i, self.stats),
            )
        check((self.stats["excess"] > 0) == previous, self.stats)
        if not previous:
            check(self.loads == {4}, "expected scalar reads")


def exercise(linux, path, role, arm):
    m = Membership(path, role, arm)
    for n, empty in cases():
        for turn, arc, ids in table(linux, m.m, n, empty):
            for target in (0, *ids[0], *ids[1], 0xFFFFFFFF):
                m.run(turn, arc, ids, target)
    print(
        m.stats,
        "slots",
        sorted(m.offsets),
        "widths",
        sorted(m.loads),
        "sites",
        list(map(hex, sorted(m.sites))),
    )
    m.check(role == "previous")
    if role == "original":
        check(m.offsets == ({(0, 0), (1, 24)} if arm else {(0, 8), (1, 32)}))
        check(m.sites == ({0x49A01C, 0x49A064} if arm else {0x462B85, 0x462BD5}))
    try:
        m.check(role != "previous")
    except AssertionError:
        print("rejected opposite scan", flush=True)
    else:
        raise AssertionError("negative accepted")


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    for role in ("player", "previous"):
        cli.add_argument("--" + role, action="extend", nargs="+", type=Path, default=[])
    a = cli.parse_args()
    if not __debug__:
        cli.error("machine checks require assertions")
    if not a.player and not a.previous:
        cli.error("supply at least one player or previous image")
    images = player_elf_machines(a.player, a.previous)
    if not a.player:
        print("SKIP no current player comparison")
    linux = LinuxOracle()
    for path, arm in ((LINUX, False), (ANDROID, True)):
        exercise(linux, path, "original", arm)
        gc.collect()
    for path, machine in images.items():
        exercise(
            linux, path, "previous" if path in a.previous else "player", machine == 183
        )
        gc.collect()


if __name__ == "__main__":
    main()

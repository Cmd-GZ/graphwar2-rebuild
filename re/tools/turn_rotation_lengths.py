#!/usr/bin/env python3
"""Inspect turn rotation on Linux/Android 2.0.60 and controlled Linux builds.

Supply three weak module lookups, import services and guest state. Observe the
actual get_alive, vector access, cursor stores and queued events. Length changes
during the lookup are emulator-only markers, never legal concurrent Rust writes.
"""

from argparse import ArgumentParser
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn.arm64_const import (
    UC_ARM64_REG_X0 as X,
    UC_ARM64_REG_X30 as LR,
    UC_ARM64_REG_PC as PC,
)
from unicorn.x86_const import (
    UC_X86_REG_RDI as DI,
    UC_X86_REG_RSI as SI,
    UC_X86_REG_RDX as DX,
)
from unicorn.x86_const import (
    UC_X86_REG_RSP as SP,
    UC_X86_REG_RIP as IP,
    UC_X86_REG_RAX as AX,
)
from linux_history_names import LINUX, ANDROID, pinned
from linux_oracle import LinuxOracle
from module_container_oracle import AndroidOracle, targets
from player_machine import Machine, player_elf_machines
from manager_callbacks import seed_map
from entity_setup_platforms import buckets

U64 = (1 << 64) - 1
MASK = (1 << 32) - 1
NAMES = ("life", "tick", "cfg")
MODULE = ("GraphwarLifeManager", "GraphwarTickHandler", "GraphwarModeManager")


class Fault(Exception):
    pass


def event(m, p):
    tag = m.rq(p) - (1 << 63)
    assert tag in (43, 49), tag
    return (tag,) + unpack(
        "<II" if tag == 43 else "<IB", m.rd(p + 8, 8 if tag == 43 else 5)
    )


def location(m, p):
    file, n, line, col = unpack("<QQII", m.rd(p, 24))
    assert (
        n == len(b"src/graphwar_turn_manager.rs")
        and m.rd(file, n) == b"src/graphwar_turn_manager.rs"
    )
    return line, col


def store(m, p, v):
    m.wr(p, pack("<Q", v))


class Bench:
    def __init__(self, linux, path):
        self.linux = linux
        self.path = path
        self.arm = path == ANDROID
        self.regs = (X, X + 1, X + 2) if self.arm else (DI, SI, DX)
        self.pc = PC if self.arm else IP
        if path in (LINUX, ANDROID):
            pinned(path)
            if self.arm:
                m = AndroidOracle()
                self.entry, alive, add, bounds, zero = (
                    0x49B3E8,
                    0x4979A8,
                    0x3D7A40,
                    0x836E14,
                    0x83810C,
                )
            else:
                m = Machine(path, reference=True)
                self.entry, alive, add, bounds, zero = (
                    0x463DA0,
                    0x454950,
                    0x3D3530,
                    0x9254BF,
                    None,
                )
                assert m.rq(0x9BAC40) == bounds and m.rq(0x9BAC80) == add
            getters = {
                name: p for name, _, _, _, p in targets("arm64" if self.arm else "x86")
            }
            lookup = [getters[k] for k in MODULE]
        else:
            m = Machine(path)
            self.entry = m.pick("::GraphwarTurnManager>::next_turn")
            alive = m.pick("::GraphwarLifeManager>::get_alive")
            add = m.pick("::GraphwarEventQueue>::add_event")
            bounds = m.one("core::panicking::panic_bounds_check")
            zero = m.one("core::panicking::panic_const::panic_const_rem_by_zero")
            lookup = []
            for k in MODULE:
                [getter] = [
                    p
                    for p, name in m.symbols
                    if "::get_module_wk::<" in name and name.endswith("::" + k + ">")
                ]
                lookup.append(getter)
        self.m = m
        (
            self.turn,
            self.arc,
            self.q,
            self.life,
            self.inner,
            self.tick,
            self.cfg,
            self.buf,
        ) = [m.alloc(n) for n in (56, 120, 88, 136, 120, 104, 96, 72 * 16)]
        m.wr(self.turn, pack("<7Q", 8, 1, U64, self.turn, self.q, 0, self.arc))
        store(m, self.life + 40, self.inner)
        self.lookups = dict(zip(lookup, NAMES, strict=True))
        for p, cb in [
            (alive, self.get),
            (add, self.add),
            (bounds, self.bounds),
            (zero, self.zero),
            *[(x, self.lookup) for x in lookup],
        ]:
            if p:
                m.uc.hook_add(UC_HOOK_CODE, cb, begin=p, end=p)
        m.uc.ctl_flush_tb()

    def caller(self, u):
        if self.arm:
            return u.reg_read(LR) - 4
        m = self.m
        ret = m.rq(u.reg_read(SP))
        if m.rd(ret - 6, 2) == b"\xff\x15":
            return ret - 6
        assert m.rd(ret - 5, 1) == b"\xe8", hex(ret)
        return ret - 5

    def lookup(self, u, pc, *_):
        m = self.m
        name = self.lookups[pc]
        self.looked.append(name)
        obj = getattr(self, name)
        assert (
            u.reg_read(self.regs[0]) == self.turn + 40
            and m.rq(obj) == 8
            and m.rq(self.arc + 16) == 0
        )
        store(m, obj, 9)
        if self.arm:
            u.reg_write(X, obj)
            u.reg_write(PC, u.reg_read(LR))
        else:
            sp = u.reg_read(SP)
            u.reg_write(AX, obj)
            u.reg_write(SP, sp + 8)
            u.reg_write(IP, m.rq(sp))

    def get(self, u, *_):
        m = self.m
        assert (
            u.reg_read(self.regs[0]) == self.life + 24
            and m.rq(self.arc + 16) == 1
            and m.rq(self.life + 16) == 1
        )
        sid = u.reg_read(self.regs[1]) & MASK
        self.ids.append(sid)
        self.trace.append(("alive", hex(self.caller(u)), sid))
        if self.replace is not None:
            assert m.rq(self.lens) == self.initial and m.rq(self.lens - 16) == 3
            store(m, self.lens, self.replace)
            self.trace.append(("replace", "host", self.replace))
            self.replace = None

    def add(self, u, *_):
        m = self.m
        assert (
            u.reg_read(self.regs[0]) == self.q + 24
            and m.rq(self.q + 16) == U64
            and m.rq(self.arc + 16) == 1
        )
        ev = event(m, u.reg_read(self.regs[1]))
        self.events.append(ev)
        self.trace.append(("add", hex(self.caller(u)), ev))

    def bounds(self, u, *_):
        i, n, p = [u.reg_read(r) for r in self.regs]
        raise Fault("bounds", hex(self.caller(u)), location(self.m, p), i, n)

    def zero(self, u, *_):
        raise Fault(
            "zero", hex(self.caller(u)), location(self.m, u.reg_read(self.regs[0]))
        )

    def mem(self, u, kind, p, n, v, _):
        if not self.watching:
            return
        label = {self.lens: "len", self.lens + 8: "cur", self.life + 16: "borrow"}.get(
            p
        )
        if label is None:
            assert self.data <= p < self.data + 12 and n == 4 and kind == UC_MEM_READ, (
                hex(p),
                n,
            )
            label = "index"
        else:
            assert n == 8
        pc = hex(u.reg_read(self.pc))
        if kind == UC_MEM_READ:
            val = int.from_bytes(self.m.rd(p, n), "little")
            self.trace.append((label, pc, val))
        else:
            self.trace.append((label + "!", pc, v & U64))
            if self.restore and label == "borrow" and v == 0:
                self.releases += 1
                if self.releases == 2:
                    assert self.m.rq(self.lens) == 0
                    store(self.m, self.lens, 3)
                    self.trace.append(("restore", "host", 3))
                    self.restore = False

    def vector(self, ids, n, cur):
        if not ids:
            return 0, 4, 0, cur
        m = self.m
        p = m.alloc(len(ids) * 4)
        if not self.arm:
            m.blocks[p] = len(ids) * 4, 4
        m.wr(p, pack(f"<{len(ids)}I", *ids))
        return len(ids), p, n, cur

    def run(
        self, axis, length=2, cur=0, alive=(1010, 1030), replace=None, restore=False
    ):
        m = self.m
        self.ids, self.events, self.trace, self.looked = [], [], [], []
        self.replace = replace
        self.initial, self.restore, self.releases = length, restore, 0
        self.watching = False
        for rc in (self.life, self.inner, self.tick, self.cfg):
            m.wr(rc, pack("<3Q", 8, 1, 0))
        m.wr(self.tick + 88, pack("<I", 0))
        m.wr(self.cfg + 48, b"\x01")
        m.wr(self.q, pack("<11Q", 8, 1, 0, 16, self.buf, 14, 0, 0, 8, 0, 0))
        m.wr(self.buf, b"\x55" * (16 * 72))
        mode = int(axis == "sim")
        outer = axis == "outer"
        vec = (
            self.vector([101, 102, 103], length, cur)
            if outer
            else self.vector([101], 1, 0)
        )
        m.wr(self.arc, pack("<7QII", 8, 1, 0, *vec, 1, 0xCAFEBABE))
        m.wr(self.arc + 112, bytes([mode]))
        rows = (
            {pid: self.vector([pid * 10], 1, 0) for pid in (101, 102, 103)}
            if outer
            else {101: self.vector([1010, 1020, 1030], length, cur)}
        )
        seed_map(
            self.linux,
            m,
            self.arc + 64,
            40,
            {pid: pack("<II4Q", pid, 0, *row) for pid, row in rows.items()},
        )
        seed_map(
            self.linux,
            m,
            self.inner + 24,
            8,
            {sid: pack("<IB3x", sid, int(sid in alive)) for sid in (1010, 1020, 1030)},
        )
        self.lens = self.arc + 40 if outer else buckets(m, self.arc + 64, 40)[101] + 24
        self.data = m.rq(self.lens - 8)
        assert m.rq(self.lens) == length
        handles = [
            m.uc.hook_add(
                UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.mem, begin=p, end=p + n - 1
            )
            for p, n in ((self.lens, 16), (self.data, 12), (self.life + 16, 8))
        ]
        m.uc.ctl_flush_tb()
        self.watching = True
        self.fault = None
        try:
            m.invoke(self.entry, self.turn + 24)
        except Fault as e:
            self.fault = e.args
        finally:
            self.watching = False
            for h in handles:
                m.uc.hook_del(h)
        assert self.replace is None
        if self.fault:
            assert (
                not self.events and m.rq(self.arc + 16) == 1 and self.looked == ["life"]
            )
        else:
            assert self.looked == list(NAMES) and self.events[-1] == (49, 3600, 1)
            assert all(
                m.rq(rc) == 8 and m.rq(rc + 16) == 0
                for rc in (self.life, self.tick, self.cfg, self.q, self.arc)
            )
            assert m.rq(self.q + 48) == len(self.events)
            assert self.events == [
                event(m, self.buf + (14 + i) % 16 * 72) for i in range(len(self.events))
            ]
        return self.ids, self.events, self.fault


AXES = ("outer", "seq", "sim")
# G: reload with zero guard. R: reload without guard. C: entry count, current bounds.
PATTERNS = {
    "reference": "GCC",
    "player": "GCC",
    "base": "RRR",
    "cache": "RCC",
    "seq": "RCR",
    "sim": "RRC",
    "split": "RCC",
    "outer": "CCC",
}
# Entry count, next length, fault call, source line/column. Normal (narrow) division.
SITES = {
    LINUX: (
        (0x4640A3, 0x464203, None, None),
        (0x464154, 0x4641A9, 0x464827, (320, 70)),
        (0x463F27, 0x463F79, 0x464809, (283, 78)),
    ),
    ANDROID: (
        (0x49B618, 0x49B6FC, None, None),
        (0x49B698, 0x49B6A8, 0x49BC10, (320, 70)),
        (0x49B4EC, 0x49B4F8, 0x49BC00, (283, 78)),
    ),
}


def values(b, key):
    return [value for kind, pc, value in b.trace if kind == key]


def assert_outcome(b, axis, ids, winner):
    pid = winner // 10 if axis == "outer" and winner else 101
    events = [(43, pid, winner)] if winner or axis == "sim" else []
    assert b.fault is None and b.ids == ids and b.events == events + [(49, 3600, 1)], (
        axis,
        b.trace,
        b.fault,
    )
    assert values(b, "index") == ([x // 10 for x in ids] if axis == "outer" else ids)
    if axis == "sim":
        assert bool(buckets(b.m, b.arc + 64, 40)) == bool(winner)


def steady(b):
    rows = []
    for axis in AXES:
        for n in range(4):
            for start in sorted(set([0, *range(n)])):
                for mask in range(1 << n):
                    live = tuple(1010 + i * 10 for i in range(n) if mask & (1 << i))
                    b.run(axis, n, start, live)
                    checked, stores, winner = [], [], 0
                    for step in range(1, n + 1):
                        cur = (start + step) % n
                        stores.append(cur)
                        sid = 1010 + cur * 10
                        checked.append(sid)
                        if sid in live:
                            winner = sid
                            break
                    assert_outcome(b, axis, checked, winner)
                    assert values(b, "cur!") == stores
                    rows.append((b.ids, b.events, values(b, "cur!")))
    assert len(rows) == 105
    return rows


def wide(b):
    for axis in AXES:
        for cur in (MASK, MASK + 2, U64):
            i = ((cur + 1) & U64) % 3
            sid = 1010 + i * 10
            b.run(axis, 3, cur, alive=(1010, 1020, 1030))
            assert_outcome(b, axis, [sid], sid)
            assert values(b, "cur!") == [i]


def marker(b, axis, n, pattern, *, restore=False, dead=False):
    width = 3 if restore else 2
    cur = 0 if n == 3 or restore else 1
    alive = () if dead else ((1010, 1030) if cur == 0 else (1020, 1030))
    b.run(axis, width, cur, alive, n, restore)
    assert values(b, "replace") == [n]
    # A dead player is removed after announcement, which copies its row again.
    end = next((i for i, item in enumerate(b.trace) if item[0] == "add"), len(b.trace))
    if pattern == "G":
        expected = [
            ("len", width),
            ("borrow!", 1),
            ("len", width),
            ("borrow!", 0),
            ("borrow!", 1),
            ("len", n),
        ]
        if restore:
            expected.extend([("borrow!", 0), ("borrow!", 1), ("len", 3)])
        elif n < 2 or dead:
            expected.append(("borrow!", 0))
        assert [
            (key, v) for key, pc, v in b.trace[:end] if key in ("len", "borrow!")
        ] == expected, b.trace
    if b.path in SITES:
        entry, reload, fail, source = SITES[b.path][AXES.index(axis)]
        pcs = [pc for key, pc, v in b.trace[:end] if key == "len"]
        assert pcs == [hex(entry)] + [hex(reload)] * (3 if restore else 2)
        assert [v for key, pc, v in b.trace[:end] if key == "len"] == (
            [3, 3, 0, 3] if restore else [2, 2, n]
        )
        if b.fault:
            assert b.fault[1:3] == (hex(fail), source)
    first = 1020 if cur == 0 else 1010
    first_i = 1 if cur == 0 else 0
    if pattern == "C" and n < 2:
        assert b.fault and b.fault[0] == "bounds" and b.fault[3:] == (first_i + 1, n)
        assert b.ids == [first] and values(b, "cur!") == [first_i, first_i + 1]
        assert values(b, "index") == [first // 10 if axis == "outer" else first]
        return "bounds"
    if pattern == "R" and n == 0:
        assert b.fault and b.fault[0] == "zero" and b.ids == [first]
        assert values(b, "cur!") == [first_i]
        return "zero"
    if pattern == "G" and n == 0:
        assert axis == "outer"
        assert values(b, "borrow!") == [1, 0] * (3 if restore else 2)
        assert values(b, "cur!") == ([1, 2] if restore else [0])
        assert values(b, "restore") == ([3] if restore else [])
        assert_outcome(
            b, axis, [1020, 1030] if restore else [1010], 1030 if restore else 0
        )
        return "resume" if restore else "skip"
    sid = 1010 if n == 1 or pattern == "C" else 1030
    assert values(b, "cur!") == [first_i, (sid - 1010) // 10]
    assert_outcome(b, axis, [first, sid], sid if sid in alive else 0)
    return "repeat" if n == 1 else sid


FINGERPRINTS = {
    "G": ("skip", "repeat", 1030),
    "C": ("bounds", "bounds", 1010),
    "R": ("zero", "repeat", 1030),
}


def check_signature(role, result):
    assert result == tuple(FINGERPRINTS[k] for k in PATTERNS[role]), (role, result)


def run_markers(b, role, negative, trace):
    sig = []
    for axis, pattern in zip(AXES, PATTERNS[role], strict=True):
        points = []
        for n in (0, 1, 3):
            points.append(marker(b, axis, n, pattern))
            if trace:
                print(axis, n, b.trace, b.fault)
            if n == 0:
                site = b.fault[1:3] if b.fault else None
        # An enlarged roster does not extend the original iteration budget.
        assert marker(b, axis, 3, pattern, dead=True) == points[-1]
        print(axis, points, site)
        sig.append(tuple(points))
    third = marker(b, "outer", 0, PATTERNS[role][0], restore=True)
    if trace:
        print("restore", b.trace, b.fault)
    assert third == {"G": "resume", "C": "bounds", "R": "zero"}[PATTERNS[role][0]]
    sig = tuple(sig)
    check_signature(role, sig)
    if negative:
        # Single-axis, single-observation counterexamples, including zero guard.
        for i in range(3):
            for j in range(3):
                row = sig[i][:j] + ("wrong",) + sig[i][j + 1 :]
                reject(role, sig[:i] + (row,) + sig[i + 1 :])
        for other in sorted(set(PATTERNS.values()) - {PATTERNS[role]}):
            reject(role, tuple(FINGERPRINTS[k] for k in other))
    return sig


def reject(role, sig):
    try:
        check_signature(role, sig)
    except AssertionError:
        return
    raise AssertionError("wrong rotation signature accepted")


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument(
        "--matrix",
        type=Path,
        help="Directory containing the six controlled Linux builds and SHA256SUMS",
    )
    parser.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="Expect original rotation signature on another Linux x86_64 player",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assert statements")
    builds = []
    if args.matrix:
        sums = {
            name: h
            for h, name in (
                row.split()
                for row in (args.matrix / "SHA256SUMS").read_text().splitlines()
            )
        }
        for role in ("base", "cache", "seq", "sim", "split", "outer"):
            p = args.matrix / (role + ".so")
            assert sha256(p.read_bytes()).hexdigest() == sums[p.name], p.name
            builds.append((role, p))
    builds.extend(("player", p) for p in args.player)
    assert all(
        arch == 62 for arch in player_elf_machines([p for _, p in builds]).values()
    )
    linux = LinuxOracle()
    expected = None
    for role, p in [("reference", LINUX), ("reference", ANDROID)] + builds:
        digest = sha256(p.read_bytes()).hexdigest()
        b = Bench(linux, p)
        print(
            role,
            "arm64" if b.arm else "x86_64",
            p.name,
            digest,
            hex(b.entry),
            flush=True,
        )
        data = steady(b)
        if expected is None:
            expected = data
        assert data == expected
        wide(b)
        run_markers(b, role, args.negative, args.trace)
        assert sha256(p.read_bytes()).hexdigest() == digest
        print(
            "steady",
            len(data),
            "wide",
            9,
            "markers",
            13,
            "negative",
            14 if args.negative else 0,
            "role",
            PATTERNS[role],
            flush=True,
        )
        del b
        gc.collect()


if __name__ == "__main__":
    main()

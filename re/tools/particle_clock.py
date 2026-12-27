#!/usr/bin/env python3
"""Probe the original replay, host clock, RNG calls and EffectDrawer on one redacted projection."""

import argparse
import ctypes
import gzip
import hashlib
import json
import struct
from collections import Counter, defaultdict
from pathlib import Path

from effect_draw_oracle import Draw
from game_client_oracle import DI, SI, SP
from linux_oracle import REF_DIR
from linux_oracle import _require as check
from player_machine import Machine
from v3_gap_b6_backend_drop import disasm_x64, resolve_x64_call
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_R12 as R12,
)
from unicorn.x86_const import (
    UC_X86_REG_RAX as AX,
)
from unicorn.x86_const import (
    UC_X86_REG_RDX as DX,
)
from unicorn.x86_const import (
    UC_X86_REG_XMM0 as X0,
)
from unicorn.x86_const import UC_X86_REG_XMM1 as X1

if not __debug__:
    raise SystemExit("Enable Python assertions to run the upstream emulator checks.")
TICK = 16_666_666
FIRST = 510842
TARGET = 511381
SHOT = 511041
PAIRS = {
    510966: (180491, 3),
    510974: (180492, 1),
    510983: (180495, 0),
    511041: (180493, 1),
    511061: (180494, 0),
}
SURVIVE = (180491, 180492, 180493)
PC = {
    3: [0x4EAB54, 0x4EABA7, 0x4EABE2] * 64,
    1: [0x4EAD44, 0x4EAD97, 0x4EADD2] * 64,
    0: [0x4EA77D, 0x4EA7BB] * 64 + [0x4EAF3D, 0x4EAF7B] * 16,
    2: [0x4EA950, 0x4EA98B, 0x4EAA1E, 0x4EAA59] * 96,
}


def digest(b):
    return hashlib.sha256(b).hexdigest()


def rows():
    p = REF_DIR / "replays" / "gw2-replays-snapshot" / "replays" / "1783413739"
    data = p.read_bytes()
    check(
        digest(data) == "5ec7233c790be737122abd942553815d98254c2353ec2accd05a49011d749cb3",
        "unexpected replay",
    )
    # Copy only the 32 needed terrain, clock and effect events into the in-memory guest.
    # Preserve wire decimals verbatim. No projection files and no player fields.
    counts = Counter()
    for i, line in enumerate(gzip.decompress(data).splitlines()):
        r = json.loads(line)
        k, v = next(iter(r["event"].items()))
        if k in ("EffectInfo", "DestroyObstacle", "AddObstacle", "ClearObstacles", "GameStateInfo"):
            counts[k] += 1
            if k == "EffectInfo":
                check(r["tick"] == FIRST and PAIRS[v["start_tick"]][0] == v["effect_id"], (i, r["tick"]))
            yield r["tick"], line.split(b'"event":', 1)[1].rsplit(b',"tick":', 1)[0]
    check(
        i == 129
        and counts
        == dict(EffectInfo=5, DestroyObstacle=3, AddObstacle=18, ClearObstacles=1, GameStateInfo=5),
        (i + 1, counts),
    )


MASK = 2**64 - 1


def q(*args):
    return struct.pack(f"<{len(args)}Q", *args)


def particle_state(m, x):
    p, n = struct.unpack("<QQ", m.rd(x + 8, 16))
    check(n in (64, 80), ("particle count", n))
    # Length, center, source tick, expiry pair and non-padding particle bytes.
    return m.rd(x + 16, 36) + b"".join(m.rd(p + i * 48, 41) for i in range(n))


class Mirror(Machine):
    """Drive the second binary from the original's constructor, tick and map inputs."""

    def __init__(self, path):
        super().__init__(path)
        self.libm.sincos.restype = None
        self.manager = self.alloc(96)
        arc = self.alloc(48)
        self.grid = self.alloc(600000)
        self.wr(self.manager + 24, q(arc))
        self.wr(arc, q(1, 1, 0, 600000, self.grid, 600000))
        self.last_grid = -1
        self.rng = self.alloc(384)
        self.wr(self.rng, q(1, 1))
        self.acq = self.words = self.built = self.steps = self.checked = 0
        self.calls = []
        self.groups = {}
        [self.make] = [
            p for p, n in self.symbols if "::effect_drawer::" in n and "::EffectData>::new" in n
        ]
        [self.step] = [
            p
            for p, n in self.symbols
            if "::effect_drawer::" in n
            and ("::particles::integrate::" in n or n.endswith("::EffectDrawer>::step_effect"))
        ]
        self.old = any(p == self.step and "::particles::integrate::" in n for p, n in self.symbols)
        # Identify the constructor's five calls. A surviving next_u64 or
        # Standard::sample symbol can belong to another consumer.
        sample = (
            "<rand::distributions::Standard as rand::distributions::distribution::"
            "Distribution<f64>>::sample::<rand::rngs::thread::ThreadRng>"
        )
        wrapper = "<&mut rand::random<f64> as core::ops::function::FnMut<()>>::call_mut"
        targets = {pc: name for pc, name in self.symbols if name in (sample, wrapper)}
        calls = {
            ret: pc for ret, pc in self.call_targets(self.make, direct=True) if pc in targets
        }
        self.samples = set(calls)
        rng = self.one("rand::rngs::thread::thread_rng")
        hooks = [(rng, self.thread)]
        self.wrapper_return = None
        self.rng_kind = "next_u64"
        if self.samples:
            check(len(self.samples) == 5, ("sample sites", self.samples))
            [self.rng_entry] = set(calls.values())
            name = targets[self.rng_entry]
            check(self.rng_entry == self.one(name))
            self.rng_kind = "Standard::sample"
            if name == wrapper:
                self.rng_kind = "rand::random<f64>::call_mut"
                [self.wrapper_return] = [
                    ret for ret, pc in self.call_targets(self.rng_entry) if pc == rng
                ]
            self.uc.hook_add(UC_HOOK_CODE, self.sample, begin=self.rng_entry, end=self.rng_entry)
            for ret in self.samples:
                self.uc.hook_add(UC_HOOK_CODE, self.returned, begin=ret, end=ret)
        else:
            self.rng_entry = self.pick("rand_core::os::OsRng>> as rand_core::RngCore>::next_u64")
            hooks.append((self.rng_entry, self.word))
        for pc, fn in hooks:
            check(pc not in self.hooks)
            self.hooks[pc] = fn
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

    def call_targets(self, start, direct=False):
        end = min(pc for pc, _ in self.symbols if pc > start)
        for ins in disasm_x64(self.rd(start, end - start), start):
            if ins.mnemonic != "call" or (direct and ins.size != 5):
                continue
            if dest := resolve_x64_call(ins, self.relative_slots):
                yield ins.address + ins.size, dest[0]

    def sample(self, u, *_):
        # Seed one complete word in the guest's block. Let the guest advance
        # its index and execute the original shift and f64 conversion.
        ret = self.rq(u.reg_read(SP))
        check(ret in self.samples, ("sample return", ret))
        if self.wrapper_return is not None:
            # Here the caller acquires and releases ThreadRng inside call_mut.
            check(self.rq(self.rng) == 1 and self.acq == self.words)
        else:
            check(self.rq(u.reg_read(SI)) == self.rng)
            check(self.rq(self.rng) == 2 and self.acq == self.words + 1)
        self.calls.append(ret - 5)
        self.wr(self.rng + 16, q(self.stream[self.words]))
        self.wr(self.rng + 0x110, q(0))

    def returned(self, u, pc, *_):
        check(self.calls[-1] == pc - 5 and self.rq(self.rng + 0x110) == 2)
        if self.wrapper_return is not None:
            check(self.rq(self.rng) == 1 and self.acq == self.words + 1)
        expected = (self.stream[self.words] >> 11) * 2**-53
        check(q(u.reg_read(X0) & MASK) == struct.pack("<d", expected), "Standard::sample")
        self.words += 1

    def host(self, u, name):
        if name == "sincos":
            angle = struct.unpack("<d", q(u.reg_read(X0) & MASK))[0]
            s, c = ctypes.c_double(), ctypes.c_double()
            self.libm.sincos(ctypes.c_double(angle), ctypes.byref(s), ctypes.byref(c))
            self.wr(u.reg_read(DI), struct.pack("<d", s.value))
            self.wr(u.reg_read(SI), struct.pack("<d", c.value))
            return
        return super().host(u, name)

    def thread(self, u):
        if self.wrapper_return is not None:
            check(self.rq(u.reg_read(SP)) == self.wrapper_return and self.acq == self.words)
        check(self.rq(self.rng) == 1)
        self.wr(self.rng, q(2))
        self.acq += 1
        return self.rng

    def word(self, u):
        check(self.rq(self.rng) == 2 and u.reg_read(DI) == self.rng + 16)
        self.calls.append(self.rq(u.reg_read(SP)) - 5)
        ret = self.stream[self.words]
        self.words += 1
        return ret

    def sync(self, m, u, x, age, now):
        if self.last_grid != len(m.paints):
            self.last_grid = len(m.paints)
            arc = m.rq(u.reg_read(SI) + 24)
            check(m.rq(arc + 40) == 600000)
            self.wr(self.grid, m.rd(m.rq(arc + 32), 600000))
        if age not in self.groups:
            check(self.words == m.news[-1][3], (self.words, m.news[-1]))
            check(m.news[-1][2] == age)
            rec = self.groups[age] = self.alloc(56)
            self.uc.reg_write(X0, m.center[0])
            self.uc.reg_write(X1, m.center[1])
            self.stream = m.supply
            self.invoke(self.make, rec, PAIRS[age][1], age, 1)
            self.built += 1
            check(self.rq(self.rng) == 1)
            check(self.acq == self.words == len(m.supply), (self.acq, self.words, len(m.supply)))
            check(particle_state(m, x) == particle_state(self, rec), ("constructor", age, now))
        rec = self.groups[age]
        self.uc.reg_write(X0, u.reg_read(X0) & MASK)
        if self.old:
            self.invoke(
                self.step, self.rq(rec + 8), self.rq(rec + 16), now, int(age < now), self.manager
            )
        else:
            self.invoke(self.step, rec, self.manager, now)
        self.steps += 1
        self.source = x
        self.result = particle_state(self, rec)

    def compared(self, m):
        check(particle_state(m, self.source) == self.result, ("step", self.steps))
        self.checked += 1


class Sim(Draw):
    def __init__(self, mode, mirror):
        super().__init__()
        self.words = []
        self.mirror = mirror
        self.supply = []
        if mirror:
            for site in (0x3CB1A2, 0x4E2B68):
                self.trace(site, lambda u, pc: mirror.compared(self))
        self.acquisitions = []
        self.sites = []
        self.calls0 = Counter()
        self.hits = Counter()
        self.allsubs = Counter()
        self.bits = {}
        self.source = 0
        self.paints = []
        check(self.rq(0x9BB290) == 0x750180)
        check(struct.unpack("<d", self.rd(0x19F9F0, 8)) == (1 / 600,))
        check(struct.unpack("<d", self.rd(0x19F578, 8)) == (2**-53,))
        acq = self.hook_funcs[0x750180]

        def fetch(u):
            self.acquisitions.append(self.rq(u.reg_read(SP)) - 2)
            return acq(u)

        self.hook_funcs[0x750180] = fetch
        self.trace(
            0x3F11E0, lambda u, a: self.paints.append((self.u32(self.tick + 64), u.reg_read(DX) & 255))
        )
        self.trace(0x4EB585, self.collision)
        self.trace(0x4EB58A, self.hit)
        self.trace(0x4EB628, self.bound_check)
        self.trace(0x3CB189, self.built)
        self.trace(0x3CB184, self.build_id)
        self.news = []
        self.mode = mode
        self.times = defaultdict(list)
        self.by = defaultdict(list)
        self.draworder = []
        for pc, reg in ((0x4E32FE, R12), (0x4E347E, R12), (0x4E2B1D, DI), (0x4E1836, AX)):
            self.trace(pc, lambda u, a, r=reg: self.clock(u, a, r))
        self.trace(0x4E1907, self.group)
        self.trace(0x4EB450, self.advance_probe)
        self.trace(0x4EA690, self.new)
        self.run("ready")
        row = self.start(list(rows()))
        self.connected = True
        self.pairs.append((self.registry[-11][-1], self.tick - 24))
        check(row["clock"] == 510842 and row["cursor"] == 21)
        a, b = self.frame(0)
        check(a["clock"] == 510842 and a["cursor"] == 27 and a["frozen"] == 0)
        c = self.step("toggle", 0)
        check(c["clock"] == 510842 and c["frozen"] is None)

    def build_id(self, u, pc):
        from unicorn.x86_const import UC_X86_REG_RBX as BX

        self.effect = u.reg_read(BX) & 0xFFFFFFFF

    def built(self, u, pc):
        self.sites.append((self.effect, self.draws))

    def collision(self, u, pc):
        age, now, first = self.source
        p = u.reg_read(SI)
        i = (p - first) // 48
        self.allsubs[(age, i)] += 1
        if p == first:
            self.calls0[(age, now)] += 1

    def hit(self, u, pc):
        if u.reg_read(AX) & 255:
            self.hits[self.source[0]] += 1

    def bound_check(self, u, pc):
        from unicorn.x86_const import UC_X86_REG_RBX as BX
        from unicorn.x86_const import UC_X86_REG_XMM3 as X3

        age, now, first = self.source
        if age == SHOT and u.reg_read(BX) == first:
            self.bits[(now, self.calls0[(age, now)])] = (
                u.reg_read(X0) & ((1 << 64) - 1),
                u.reg_read(X3) & ((1 << 64) - 1),
            )

    def clock(self, u, pc, reg):
        p = u.reg_read(reg)
        check(p + 24 == self.tick)
        self.times[pc].append(self.u32(p + 88))

    def group(self, u, pc):
        self.cur = self.u32(u.reg_read(DX) - 64)
        self.draworder.append((self.cur, len(self.prims)))

    def advance_probe(self, u, pc):
        x = u.reg_read(DI)
        age = self.u32(x + 40)
        now = u.reg_read(DX) & 0xFFFFFFFF
        delta = struct.unpack("<d", struct.pack("<Q", u.reg_read(X0) & ((1 << 64) - 1)))[0]
        self.source = age, now, self.rq(x + 8)
        if self.mirror:
            self.mirror.sync(self, u, x, age, now)
        self.by[age].append((now, delta, self.rq(u.reg_read(SP))))

    def summarize(self):
        self.draworder.clear()
        out = self.draw()
        check(out[0][0] == "t")
        groups = {}
        for k in sorted(self.buckets(self.scene + 48, 64), key=self.u32):
            obj = self.u32(k)
            buf = self.rq(k + 16)
            n = self.rq(k + 24)
            phase = tuple(self.rd(buf + i * 48 + 40, 1)[0] for i in range(n))
            points = tuple(self.rd(buf + i * 48, 41) for i in range(n))
            active = tuple(self.u32(buf + i * 48 + 32) for i in range(n))
            groups[obj] = (points, phase, active)
        calls = {}
        for i, (obj, a) in enumerate(self.draworder):
            b = self.draworder[i + 1][1] if i + 1 < len(self.draworder) else len(out)
            calls[obj] = out[a:b]
        check(groups.keys() == calls.keys(), (groups.keys(), calls.keys()))
        return groups, calls

    def new(self, u, a):
        self.center = (u.reg_read(X0) & MASK, u.reg_read(X1) & MASK)
        self.news.append(
            (self.u32(self.tick + 64), u.reg_read(SI) & 0xFF, u.reg_read(DX) & 0xFFFFFFFF, self.draws)
        )

    def next_word(self, u):
        self.words.append(self.rq(u.reg_read(SP)) - 5)
        check(self.rq(self.rng) == 9 and u.reg_read(DI) == self.rng + 16)
        word = super().next_word(u)
        if self.mode == "low":
            word ^= 2047
        if self.mode == "all":
            word ^= 0x4000000000000000
        if self.mode == "single" and self.draws == 1:
            word ^= 0x4000000000000000
        if self.mode == "explosion" and (385 <= self.draws <= 544 or 737 <= self.draws <= 896):
            word ^= 0x4000000000000000
        self.supply.append(word)
        return word

    def frame(self, delta):
        a = self.step("frame", delta)
        b, _ = self.run("frame")
        return a, b


def frame_times(period=0, lag=0, end=TARGET):
    if period:
        return sorted(set(range(FIRST + period, end, period)) | {end})
    # Only vary the first catch-up for group 180493.
    # Keep 60 Hz through all five births and the individual explosion expiries.
    return (
        [FIRST + 60, FIRST + 110]
        + [t for t in range(510962, 511088) if not SHOT <= t < SHOT + lag]
        + [511120, 511121, 511122, 511180, 511300, end]
    )


def trial(mode="normal", period=0, lag=0, player=None):
    m = Sim(mode, Mirror(player) if player else None)
    prev = FIRST
    times = frame_times(period, lag, TARGET)
    for i, t in enumerate(times):
        a, b = m.frame((t - prev) * TICK + int(i == 0))
        check(a["clock"] == t, (i, t, a["clock"], a["elapsed"]))
        prev = t
    check(a["cursor"] == 31 and a["clock"] == TARGET and a["frozen"] is None)
    g, c = m.summarize()
    check(m.times[0x4E32FE] == [FIRST, *times])
    check(m.times[0x4E2B1D] == list(range(FIRST + 1, TARGET + 1)))
    check(m.times[0x4E347E] == times)
    check(m.times[0x4E1836] == [TARGET])
    check(m.draws == len(m.acquisitions) == len(m.words) == len(m.supply) == 896)
    check(len(m.paints) == 21 and m.paints[:18] == [(510189, 0)] * 18)
    if not period:
        check(m.paints[18:] == [(510983, 255), (511061, 255), (511066, 255)], m.paints)
    at = 0
    lag_by_source = []
    check(len(m.news) == 5 and set(m.by) == set(PAIRS))
    for i, (now, kind, src, start) in enumerate(m.news):
        obj, exp_kind = PAIRS[src]
        check(kind == exp_kind and now == next(t for t in times if t >= src))
        lag_by_source.append(now - src)
        check(start == at)
        at += len(PC[kind])
        check(m.sites[i] == (obj, at))
        check(m.words[start:at] == PC[kind])
        check(m.acquisitions[start:at] == [p - 13 for p in PC[kind]])
        steps = m.by[src]
        check(steps[0] == (now, (now - src) / 60, 0x3CB1A2))
        expiry = next(t for t in times if t >= src + 25) if kind == 0 else TARGET
        check(steps[1:] == [(t, 1 / 60, 0x4E2B68) for t in range(now + 1, expiry + 1)])
    check(at == 896 and [obj for obj, _ in m.sites] == [180491, 180492, 180495, 180493, 180494])
    check(sorted(c) == list(SURVIVE), sorted(c))
    sub = []
    for src in (510966, 510974, 511041):
        obj, kind = PAIRS[src]
        check(len(c[obj]) == 64 and all(r[0] == "c" for r in c[obj]))
        check(g[obj][1] == (6 if kind == 3 else 3,) * 64)
        check(g[obj][2] == (src + 608,) * 64)
        age = m.by[src][0][0] - src
        count = 72 if 3 <= age <= 7 else 71
        check(
            m.hits[src] == 0 and all(m.allsubs[src, i] == count for i in range(64)),
            (src, count, m.hits[src]),
        )
        sub.append(count)
    if lag == 3:
        check(m.bits[(SHOT + 3, 30)] == (0x3FA999999999999A, 0x3FA9999999999995))
        check(m.bits[(SHOT + 3, 31)] == (0x3FA999999999999A, 0x3FAA740DA740DA6F))
        print(
            "branch",
            [(n, hex(a), hex(b)) for (t, n), (a, b) in m.bits.items() if t == SHOT + 3 and n >= 30],
        )
    if not period:
        check(lag_by_source == [0, 0, 0, lag, 0], lag_by_source)
        check(sum(map(len, m.by.values())) == 1217 - lag)
        if lag < 8:
            got = [(t - SHOT, n) for (s, t), n in m.calls0.items() if s == SHOT]
            expect = (
                ([(lag, 10 * lag + int(lag >= 3))] if lag else [])
                + [(i, 10) for i in range(lag + 1, 8)]
                + [(8, 1)]
            )
            check(got == expect, (got, expect))
    if m.mirror:
        v = m.mirror
        check(v.steps == v.checked == sum(map(len, m.by.values())), (v.steps, v.checked))
        check(v.words == 896 and v.built == 5 and v.last_grid == 21, (v.words, v.built, v.last_grid))
        # Compare reuse in first-use order, independent of code addresses.
        a0, a1, a2 = dict.fromkeys(v.calls)
        check(
            v.calls == [a0, a1, a2] * 128 + [a0, a1] * 80 + [a0, a1, a2] * 64 + [a0, a1] * 80,
            Counter(v.calls),
        )
        print(
            "player",
            hex(v.make),
            hex(v.step),
            v.rng_kind,
            hex(v.rng_entry),
            [(hex(pc), n) for pc, n in Counter(v.calls).items()],
            "builds",
            v.built,
            "steps",
            v.checked,
        )
    if not period and not lag and mode == "normal":
        print("draw order", m.draworder, "paints", Counter(m.paints))
        print("clock", [(hex(k), len(v), v[0], v[-1]) for k, v in m.times.items()])
        print("starts", m.news, "sites", [(hex(k), v) for k, v in Counter(m.words).items()])
        print("phases and particle ticks", [(k, g[k][1][0], g[k][2][0]) for k in SURVIVE])
        print(
            "calls",
            [
                (obj, len(c[obj]), digest(json.dumps(c[obj], separators=(",", ":")).encode()))
                for obj in SURVIVE
            ],
        )
        print("input checksum", digest(q(*m.supply)))
    print(
        "case",
        mode,
        "period",
        period,
        "lag",
        lag,
        "frames",
        len(times),
        "birth delays",
        lag_by_source,
        "substeps",
        sub,
        "last tick",
        m.times[0x4E1836][0],
    )
    return g, c, m.supply, sub


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--player", type=Path)
    ap.add_argument(
        "--full",
        action="store_true",
        help="Test all ten delays and nine additional original-only frame schedules",
    )
    ap.add_argument("--check", action="store_true", required=True)
    args = ap.parse_args()
    check(
        digest((REF_DIR / "game" / "libgraphwarrust.so").read_bytes())
        == "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
        "unexpected original library",
    )
    base, calls, stream, _ = trial(player=args.player)

    def compare(mode="normal", period=0, lag=0, paired=True):
        g, c, observed, sub = trial(
            mode=mode, period=period, lag=lag, player=args.player if paired else None
        )
        changed = [sum(a != b for a, b in zip(base[k][0], g[k][0], strict=True)) for k in SURVIVE]
        deltas = [sum(a != b for a, b in zip(calls[k], c[k], strict=True)) for k in SURVIVE]
        affected = sum(a != b for a, b in zip(stream, observed, strict=True))
        if mode == "normal":
            check(affected == 0)
            expected = [64 if n == 72 else 0 for n in sub]
        else:
            check(affected == dict(low=896, all=896, explosion=320, single=1)[mode])
            expected = dict(low=[0, 0, 0], all=[64, 64, 64], explosion=[0, 0, 0], single=[1, 0, 0])[mode]
        check(deltas == changed == expected, (deltas, changed, expected))
        for k in SURVIVE:
            check(all(a[3:] == b[3:] for a, b in zip(calls[k], c[k], strict=True)))
        print("different words", affected, "particles", changed, "circle positions", deltas)

    for lag in range(1, 11) if args.full else (2, 3, 8):
        compare(lag=lag)
    for mode in ("low", "single", "explosion", "all"):
        compare(mode)
    if args.full:
        for period in (1, 2, 3, 4, 6, 8, 10, 15, 20):
            compare(period=period, paired=False)
    print("all checks passed")


if __name__ == "__main__":
    main()

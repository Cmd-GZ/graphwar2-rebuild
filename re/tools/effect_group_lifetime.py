#!/usr/bin/env python3
"""Check ash transitions, clock rewinds and clear_state through both Linux players.

The scripted input deliberately separates clock changes from Tick delivery.
Scene handles, canvas operations, time and random words use controlled inputs.
"""

import argparse
import ctypes
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

from effect_base import CALLBACK, EVENTS, OBJ, TYPE, Scope
from effect_drawer_oracle import Drawer, MASK, SEED
from game_client_oracle import HIGH
from level_generator_oracle import SINCOS
from linux_oracle import LinuxOracle, SHA256, REF_DIR, emu
from player_machine import CX, DI, DX, IP, SI, SP, XMM0, rustc_196
from setup_pair import eq, q

REFERENCE = REF_DIR / "game/libgraphwarrust.so"


def uint(n):
    return pack("<I", n)


class Session(Scope):
    def __init__(self, path, previous=False):
        self.previous = previous
        self.cached = set()
        self.deliveries = []
        super().__init__(path, True)
        m = self.m
        # Scope installs the live client in the backend before ready(). Use
        # that handler for the event pump so it sees both new subscriptions.
        self.client = self.backend + 0x1F8
        self.rng = m.alloc(384)
        m.wr(self.rng, q(1, 1))
        self.cursor = self.rng + 0x110
        m.wr(self.cursor, q(2))
        self.seed, self.draws = SEED, 0
        self.loads, self.receivers = Counter(), Counter()
        m.uc.hook_add(UC_HOOK_MEM_READ, self.word, begin=self.rng + 16, end=self.cursor - 1)
        self.entries = self.entries.copy()
        if self.original:
            eq(m.client, self.client)
            self.hook(0x406520, self.drawer_check)
            self.hook(0x40A0D0, self.drawer_borrow, True)
            self.hook(m.rq(0x9BB290), self.thread)
            self.watch_receiver(0x47F700, 16)
            slot = m.rq(0x9BBED0)
            eq(m.imports.pop(slot).split("@")[0], "sincos")
            self.hook(slot, self.trig)
            circle, line = m.rq(0x9BBFC0), m.rq(0x9BC228)
            self.entries.update(clear=0x4EB2C0, handler=0x3E2830, pump=0x3D3630, add=0x3D3530)
            info, tick, build, step = 0x4E2D50, 0x4E2A30, 0x4EA690, 0x4EB450
            prune = 0x444200
        else:
            self.hook(m.pick("::RawGd<" + TYPE + ">>::check_rtti"), self.drawer_check)
            self.hook(m.pick("::RawGd<" + TYPE + ">>::bind_mut"), self.drawer_borrow, True)
            self.hook(m.one("rand::rngs::thread::thread_rng"), self.thread)
            # A symbol may survive even when this constructor inlines its call.
            # Check each actual wrapper's receiver and let the guest read the word.
            for pc, name in m.symbols:
                if name.endswith("rand_core::os::OsRng>> as rand_core::RngCore>::next_u64"):
                    self.watch_receiver(pc, 16)
                elif name.endswith((
                    "Distribution<u64>>::sample::<rand::rngs::thread::ThreadRng>",
                    "ThreadRng as rand::rng::Rng>::gen::<u64>",
                )):
                    self.watch_receiver(pc, 0)
            host = m.host
            m.host = lambda u, name: self.trig(u) if name == "sincos" else host(u, name)
            circle, line = [m.pick("::CanvasItem>::draw_" + k + "_full") for k in ("circle", "line")]
            self.entries.update(handler=m.remote, pump=m.pump, add=m.qadd)
            if any(n.endswith("::EffectDrawer>::clear_state") for _, n in m.symbols):
                self.entries["clear"] = m.pick("::EffectDrawer>::clear_state")
            else:
                self.entries["plane_clear"] = m.pick("::GraphwarPlane>::clear_state")
            info, tick = [m.pick(CALLBACK + f"ready::{{closure#{n}}}") for n in (0, 1)]
            [build] = [p for p, n in m.symbols if "::effect_drawer::" in n and "::EffectData>::new" in n]
            step = m.pick("::EffectDrawer>::step_effect")
            prune = m.pick("::EffectDrawer>::remove_expired_effects::{closure#0}>")
        self.entries.update(info=info, tick=tick, build=build, step=step, prune=prune)
        print(" ".join(f"{key}={pc:#x}" for key, pc in self.entries.items()))
        for pc, name in ((info, "info"), (tick, "tick"), (build, "build"), (prune, "prune")):
            self.hook(pc, lambda u, k=name: self.calls.append(k), True)
        self.hook(step, self.step_begin, True)
        self.hook(circle, lambda u: self.prim(u, "circle"))
        self.hook(line, lambda u: self.prim(u, "line"))
        m.uc.ctl_flush_tb()
        self.run("ready", "client")
        self.captures = {
            m.rd(m.rq(row + 16), m.rq(row + 24)).decode(): m.rq(row + 32)
            for row in LinuxOracle.buckets(m, self.table + 24, 48)
        }
        eq(set(self.captures), set(EVENTS))
        eq(len(set(self.captures.values())), 2)
        for pc, name in zip((info, tick), EVENTS, strict=True):
            self.hook(pc, lambda u, key=name: self.closure(u, key), True)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.cache_write)
        m.uc.ctl_flush_tb()
        self.clock = m.rq(self.scene + 104) + 24
        eq(self.clock, m.tick)
        self.cache = m.rd(self.scene + 96, 16)
        # The original replay client starts paused. Both builds can supply
        # the native Option<Instant>::None discriminant without guessing it.
        if self.original:
            self.method = "toggle"
            m.invoke_sparse(0x3D6080, m.backend, m.client)
        self.running = m.u32(self.clock + 40)
        eq(self.running, 10**9 if self.original or rustc_196(path) else 0xFFFFFFFF)

    def captured_storage(self, name):
        return self.storage if name in self.cached else 0

    def closure(self, u, name):
        eq(self.method, "deliver")
        eq(name, self.delivery)
        eq(self.callbacks, [])
        eq(u.reg_read(DI), self.captures[name])
        self.frame_top = u.reg_read(SP)
        self.callbacks.append("closure")

    def drawer_check(self, u):
        if self.method == "deliver":
            verb = self.text(u)
            arg = self.captures[self.delivery] if verb == "clone" else self.receiver
            eq(u.reg_read(DI), arg)
            eq(self.m.rd(arg, 24), q(*OBJ, self.captured_storage(self.delivery)))
            self.callbacks.append(verb)
        return 0

    def drawer_borrow(self, u):
        if self.method != "deliver":
            return
        self.receiver = u.reg_read(SI)
        if self.previous:
            eq(self.receiver, self.captures[self.delivery])
        else:
            eq(u.reg_read(SP) + 8 <= self.receiver <= self.frame_top - 24, True)
        self.callbacks.append("borrow")

    def binding(self, u):
        if self.method == "deliver":
            self.callbacks.append("lookup")
        return super().binding(u)

    def cache_write(self, u, access, address, size, value, data):
        if self.method != "deliver":
            return
        for name, capture in self.captures.items():
            if address < capture + 24 and capture < address + size:
                eq((self.previous, name, address), (True, self.delivery, capture + 16))
        if self.receiver and address == self.receiver + 16 and value == self.storage:
            eq(size, 8)
            if self.original:
                eq(u.reg_read(IP), 0x40A17F)
            self.callbacks.append("fill")

    def event(self, key, *items):
        # The module reads inside remote dispatch don't hold the drawer's guard.
        if self.method not in ("deliver", "toggle"):
            return super().event(key, *items)

    def registration(self, uc, access, address, size, value, data):
        if self.method == "ready":
            return super().registration(uc, access, address, size, value, data)
        eq(self.method, "deliver")
        eq(size, 8)

    def step_begin(self, u):
        self.calls.append("step")
        self.steps.append(
            (self.m.u32(u.reg_read(DI) + 40), u.reg_read(DX) & 0xFFFFFFFF, u.reg_read(XMM0) & MASK)
        )

    def watch_receiver(self, pc, offset):
        def check(u):
            eq(u.reg_read(DI), self.rng + offset)
            eq(self.m.rq(self.rng), 2)
            eq(self.m.rq(self.cursor), 0)
            self.receivers[f"{pc:#x} Rc+{offset}"] += 1

        self.hook(pc, check, True)

    def consumed(self):
        eq(self.m.rq(self.rng), 1)
        eq(self.m.rq(self.cursor), 2)
        eq(sum(self.loads.values()), self.draws)

    def thread(self, u):
        # As in sincos_oracle, supply exactly one buffered u64 per acquisition.
        self.consumed()
        self.m.wr(self.rng, q(2))
        self.m.wr(self.cursor, q(0))
        self.m.wr(self.rng + 16, q(Drawer.next_word(self, u)))
        return self.rng

    def word(self, u, access, address, size, value, data):
        eq((address, size), (self.rng + 16, 8))
        eq(self.m.rq(self.rng), 2)
        eq(self.m.rq(self.cursor), 2)
        eq(self.m.rq(address), self.seed)
        self.loads[hex(u.reg_read(IP))] += 1
        eq(sum(self.loads.values()), self.draws)

    def trig(self, u):
        theta = unpack("<d", q(u.reg_read(XMM0) & MASK))[0]
        a, b = ctypes.c_double(), ctypes.c_double()
        SINCOS(theta, ctypes.byref(a), ctypes.byref(b))
        self.m.wr(u.reg_read(DI), pack("<d", a.value))
        self.m.wr(u.reg_read(SI), pack("<d", b.value))

    def transform(self, u):
        super().transform(u)
        self.prims.append(("transform", self.floats(u, 5)))

    @staticmethod
    def floats(u, n):
        return b"".join(uint(u.reg_read(XMM0 + i) & 0xFFFFFFFF) for i in range(n))

    def prim(self, u, kind):
        eq(self.method, "draw")
        eq(u.reg_read(DX), int(kind == "circle"))
        if kind == "circle":
            eq(u.reg_read(CX), 0)
        coords = self.floats(u, 4 if kind == "circle" else 5)
        self.prims.append((kind, coords + self.m.rd(u.reg_read(SI), 16)))

    def enter_guest(self, op, *args):
        if self.original:
            self.m.invoke_sparse(self.entries[op], *args, stack=emu.STACK + emu.STACK_SZ - 0x1008)
        else:
            self.m.invoke(self.entries[op], *args)

    def clear_plane(self):
        # Some releases inline the map replacement into GraphwarPlane.
        # Supply the two Godot binds, an empty line map and one rectangle slot.
        m = self.m
        plane, entity, rect = m.alloc(0x180), m.alloc(0x180), m.alloc(16)
        m.wr(plane + 0x50, q(1, rect, 0))
        m.wr(plane + 0x80, q(m.alloc(16), 0, 0, 0, 111, 222))
        m.wr(m.rq(plane + 0x80), b"\xff" * 16)
        m.wr(entity + 0x108, b"\0")
        bound = []

        def bind(u, offset, instance):
            eq(u.reg_read(SI), plane + offset)
            guard = m.alloc(48)
            m.wr(guard, q(0, instance, 0, 1, 0, 0))
            m.wr(u.reg_read(DI), q(guard, instance, 1))
            bound.append((instance, guard))

        self.hook(m.pick("::EntityDrawer>>::bind_mut"), lambda u: bind(u, 0xE0, entity))
        self.hook(m.pick("::EffectDrawer>>::bind_mut"), lambda u: bind(u, 0xF8, self.scene))
        m.uc.ctl_flush_tb()
        self.enter_guest("plane_clear", plane)
        eq([instance for instance, _ in bound], [entity, self.scene])
        for instance, guard in bound:
            eq(m.rd(guard, 48), q(0, instance, 0, 0, 0, 0))
        eq(m.rd(entity + 0x108, 1), b"\1")
        eq(m.rq(plane + 0x60), 1)
        eq(m.rd(rect, 16), pack("<4I", 0, 0, 1000, 600))

    def deliver(self, tag, body):
        m = self.m
        self.method = "deliver"
        self.delivery = EVENTS[0 if tag == 44 else 1]
        self.receiver = 0
        self.callbacks = []
        event = m.alloc(72)
        m.wr(event, (q(HIGH + tag) + body).ljust(72, b"\0"))
        # No virtual callback owns the outer godot-cell guard during queue delivery.
        eq(m.rd(self.state, 48), self.initial)
        idle = q(0, self.scene, 0, 0, 0, 0)
        m.wr(self.state, idle)
        if tag == 44:
            self.enter_guest("handler", event, self.client, self.client + 64)
        else:
            eq(tag, 0)
            self.enter_guest("add", m.rq(self.client) + 24, event)
        self.enter_guest("pump", self.client + 8)
        expected = ["closure"] if self.previous else ["closure", "clone"]
        expected += ["borrow", "bind_mut"]
        if self.delivery not in self.cached:
            expected += ["lookup", "fill"]
        eq(self.callbacks, expected)
        self.deliveries.append((self.delivery, tuple(self.callbacks)))
        if self.previous:
            self.cached.add(self.delivery)
        self.check_rows(2)
        self.method = "delivered"
        eq(m.rd(self.state, 48), idle)
        m.wr(self.state, self.initial)
        eq(m.rq(m.rq(self.client) + 48), 0)

    def frame(self, now, *, paused=False, info=None, tick=False, clear=False):
        m = self.m
        m.wr(self.clock + 32, q(0) + uint(0 if paused else self.running))
        m.wr(self.clock + 64, uint(now))
        self.prims, self.calls, self.steps = [], [], []
        if info:
            self.deliver(44, pack("<ddIIB", -2.5, 4.0, *info, 3))
        if tick:
            self.deliver(0, uint(now))
        if clear:
            if "plane_clear" in self.entries:
                self.clear_plane()
            else:
                self.enter_guest("clear", self.scene)
        else:
            events = self.run("process", "client")
            eq(events.count(("redraw", 1, 1)), 1)
        self.run("draw", "client")
        eq(m.rd(self.scene + 96, 16), self.cache)
        self.consumed()
        eq(self.calls.count("prune"), int(not (paused or clear)))
        n = m.rq(self.scene + 16)
        pending = tuple(m.u32(m.rq(self.scene + 8) + 4 * i) for i in range(n))
        groups = []
        for row in LinuxOracle.buckets(m, self.scene + 48, 64):
            count, buf = m.rq(row + 24), m.rq(row + 16)
            eq(count, 64)
            particles = b"".join(m.rd(buf + 48 * i, 41) for i in range(count))
            groups.append((m.u32(row), m.rd(row + 24, 36), particles))
        eq(len(groups), m.rq(self.scene + 72))
        return dict(
            pending=pending,
            groups=tuple(sorted(groups)),
            mask=m.rq(self.scene + 56),
            words=self.draws,
            calls=self.calls,
            steps=self.steps,
            prims=self.prims,
        )


def negatives():
    # Remove one operation from a fresh guest after subscription. Insist on
    # the expected missing step, not just a failed comparison elsewhere.
    full = ["closure", "clone", "borrow", "bind_mut", "lookup", "fill"]
    for pc, old, tag, skip in (
        (0x4E2D82, "e8 99 37 f2 ff", 44, "clone"),
        (0x4E2A61, "e8 ba 3a f2 ff", 0, "clone"),
        (0x40A17F, "49 89 46 10", 44, "fill"),
    ):
        session = Session(None)
        session.calls = []
        body = pack("<ddIIB", -2.5, 4.0, 31, 100, 3) if tag else uint(108)
        m = session.m
        code = bytes.fromhex(old)
        eq(m.rd(pc, len(code)), code)
        m.wr(pc, b"\x90" * len(code))
        m.uc.ctl_flush_tb()
        try:
            session.deliver(tag, body)
        except AssertionError as exc:
            eq(exc.args[0], ("got", [key for key in full if key != skip], "expected", full))
            print(f"rejected {pc:#x} missing {skip}")
        else:
            raise AssertionError(f"accepted {pc:#x}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--negative", action="store_true")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--player", type=Path)
    mode.add_argument("--previous", type=Path, help="expect the historical direct borrow of each capture")
    ap.add_argument("--check", action="store_true", required=True)
    args = ap.parse_args()
    if not __debug__:
        ap.error("run with Python assertions enabled")
    emu.SO = str(REFERENCE.resolve())
    eq(sha256(REFERENCE.read_bytes()).hexdigest(), SHA256)
    player = args.player or args.previous
    print("Linux player", sha256(player.read_bytes()).hexdigest())
    print("Linux reference", SHA256)
    a, b = Session(None), Session(player, previous=args.previous is not None)
    cases = [
        # Tick 108 is sampled with and without the matching queue event.
        (99, dict(info=(31, 100)), (31,), None, None),
        (107, {}, (), 5, "line"),
        (108, {}, (), 5, "line"),
        (108, dict(tick=True), (), 6, "circle"),
        (99, {}, (), 6, "circle"),
        (769, {}, (), 6, None),
        (768, {}, (), 6, "circle"),
        (767, {}, (), 6, "circle"),
        (770, dict(paused=True), (), 6, None),
        (106, dict(info=(32, 120)), (32,), 6, "circle"),
        (106, dict(clear=True), (32,), None, None),
        (129, {}, (), 6, "circle"),
        (789, {}, (), 6, None),
        (790, {}, (), None, None),
        (129, {}, (), None, None),
    ]
    trace, counts, sizes = [], Counter(), Counter()
    for idx, (now, kwargs, pending, phase, kind) in enumerate(cases):
        left, right = a.frame(now, **kwargs), b.frame(now, **kwargs)
        for key, value in left.items():
            if value != right[key]:
                raise AssertionError((idx, now, key, repr(value)[:160], repr(right[key])[:160]))
        trace.append(left)
        eq(left["pending"], pending)
        eq(len(left["groups"]), int(phase is not None))
        for effect_id, header, particles in left["groups"]:
            eq(effect_id, 31 if idx < 10 else 32)
            eq(particles[40::41], bytes([phase]) * 64)
            sizes["particles"] += len(particles)
            sizes["headers"] += 4 + len(header)
        prims = left["prims"]
        eq([p for p, _ in prims], ["transform"] + ([kind] * 64 if kind else []))
        counts.update(p for p, _ in prims)
        counts.update(left["calls"])
        sizes["canvas"] += sum(len(raw) for _, raw in prims)
        print(
            idx,
            now,
            "paused" if kwargs.get("paused") else "-",
            pending,
            phase,
            kind,
            left["words"],
            left["calls"],
            "alpha" if kind == "circle" else "",
            hex(unpack("<I", prims[1][1][-4:])[0]) if kind == "circle" else "",
        )
    # Control: changing current_tick alone cannot transition a live group.
    for key in ("groups", "pending", "words", "mask", "prims"):
        eq(trace[1][key], trace[2][key])
    assert trace[2]["prims"] != trace[3]["prims"]
    eq(trace[3]["prims"], trace[4]["prims"])
    for row in trace[4:10]:
        eq(row["groups"], trace[3]["groups"])
    for idx, alpha in ((3, 0x3F333333), (6, 0), (7, 0x3C3F2580)):
        eq({p[-4:] for _, p in trace[idx]["prims"][1:]}, {uint(alpha)})
    eq((trace[9]["mask"], trace[10]["mask"], trace[13]["mask"]), (3, 0, 3))
    steps = [s for row in trace for s in row["steps"]]
    eq(
        steps,
        [
            (start, now, unpack("<Q", pack("<d", age / 60.0))[0])
            for start, now, age in [(100, 107, 7), (100, 108, 1), (120, 129, 9)]
        ],
    )
    for session in (a, b):
        eq([e for e, _ in session.deliveries], [EVENTS[0], EVENTS[1], EVENTS[0]])
    if args.previous:
        eq(b.cached, set(EVENTS))
        eq(sum("lookup" in seq for _, seq in b.deliveries), 2)
    else:
        eq(b.deliveries, a.deliveries)
    print("callback paths", b.deliveries)
    eq(a.draws, 384)
    eq(sum(a.receivers.values()), a.draws)
    for label, session in (("reference", a), ("player", b)):
        print(label, "RNG loads", dict(session.loads), "observed u64 entries", dict(session.receivers))
    if args.negative:
        negatives()
    label = "Historical" if args.previous else "PASS"
    print(label, len(trace), "paired draws,", len(trace) - 1, "paired processes, 1 clear")
    print("Per image:", dict(counts), "compared bytes:", dict(sizes))


if __name__ == "__main__":
    main()

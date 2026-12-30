#!/usr/bin/env python3
"""Separate two Tick subscriber orders from the resulting first-room requests.

Run Linux code under Unicorn, reusing turn_input_cut and its deferred UI,
stream and worker controls. Only the initial RandomState word varies within a
pair. For each observed profile, install its 51 extra subscribers in order.
These callbacks observe deliveries only. No recorder, renderer or socket runs.
"""

import argparse
from collections import Counter
from contextlib import nullcontext
import gc
from hashlib import sha256
from pathlib import Path
import struct
from unittest.mock import patch

from unicorn import UC_HOOK_MEM_WRITE, UC_HOOK_CODE
from player_machine import IP, DX, player_elf_machines
from input_signal_lifetime import PlayerRoom
from setup_request_oracle import Requests
from setup_control_oracle import Setup
from linux_oracle import LinuxOracle, REF_DIR, SHA256
from turn_registration_scene import load_profiles
from turn_input_cut import A, BC, CASES, WAIT, DI, FD, SI, SP, Cut, registrations, trace

split = 2 + int.from_bytes(BC[:2], "big")
FRAME = dict(A=A, B=BC[:split], C=BC[split:])
TCP = "::GraphwarClientConnectionHandler<std::net::tcp::TcpStream>>::"


def input_only(m, pid, missing):
    """Start without Requests' two setup-screen listeners, as in the player driver."""
    assert pid == 123 and not missing
    Setup.__init__(m, missing)
    m.wq(m.rq(0x9BA6B0) + 0x11E0, 0x4066C0)  # GString drop used by the editor.

    def open_only(op):
        assert op == "open"
        m.start([])
        assert not list(m.proxies())

    m.run = open_only


def seeded(path, seed, first):
    """Change the key supplied before empty table creation. Leave all maps intact."""
    if path:
        original = PlayerRoom.__init__

        def player(obj, filename, old):
            assert old == 17
            return original(obj, filename, seed, first_subscription=first)

        return patch.object(PlayerRoom, "__init__", player)
    # Run the real TLS getters as in client_table_order. The original driver
    # first builds the backend. Start that table one key before client entry.
    hook = LinuxOracle.hook

    def shared(m, pc, fn):
        if pc in (0x3E6260, 0x47B5B0, 0x45E360):
            return
        if pc == m.rq(0x9BA798):
            if not hasattr(m, "table_trace"):
                m.table_trace = []
                m.first_keys = []

                def descriptor(u, pc):
                    if u.reg_read(DI) == 0x9BA778:
                        m.table_trace.append(m.rq(u.reg_read(SP)))

                m.trace(0x94ECD0, descriptor)

                def entry(u, pc):
                    m.table_trace.append("client")
                    if first != 1:
                        assert m.u32(0x9C10C0) == 1
                        m.wr(0x9C10C0, struct.pack("<I", first))
                    m.client_first = m.u32(0x9C10C0)
                    m.prior_subscribers = sorted(
                        (n, name) for n, name, *_ in m.entries()
                    )

                m.trace(0x517690, entry)

            def keys(u):
                m.first_keys.append(len(m.table_trace))
                u.reg_write(DX, 45678)
                return seed - 1

            fn = keys
        return hook(m, pc, fn)

    return patch.object(LinuxOracle, "hook", shared)


class Notices(dict):
    """Track the last ordinary (non-peek) read of the waiting frame."""

    def __init__(self, trial):
        super().__init__({FD: b""})
        self.trial = trial

    def __setitem__(self, key, raw):
        assert key == FD
        prior = self[key]
        if prior and not raw and self.trial.n == self.trial.wait:
            assert WAIT.endswith(prior)
            self.trial.mark("R")
        return super().__setitem__(key, raw)


class Sink(dict):
    """Require all partial writes to complete while the forward call is active."""

    def __init__(self, trial):
        super().__init__()
        self.trial = trial
        self.active = None
        self.parts = []

    def start(self, u, name):
        assert self.active is None
        sp = u.reg_read(SP)
        self.active = name, sp, self.trial.m.rq(sp), self.get(FD, b"")

    def __setitem__(self, key, raw):
        assert key == FD and self.active is not None
        name, sp, caller, before = self.active
        m = self.trial.m
        assert m.uc.reg_read(SP) < sp and m.rq(sp) == caller
        prior = self.get(FD, b"")
        assert raw.startswith(prior) and 0 < len(raw) - len(prior) <= 17
        frame = before + self.trial.frames[name]
        assert frame.startswith(raw)
        if raw == frame:
            self.trial.mark("!" + name)
            self.active = None
        self.parts.append((name, len(raw) - len(prior)))
        return super().__setitem__(key, raw)

    def clear(self):
        assert self.active is None
        super().clear()


class Capture(Cut):
    def __init__(
        self,
        tables,
        path,
        seed,
        *,
        frames=FRAME,
        text=b"cos(x)",
        setup=False,
        profile=None,
    ):
        assert not setup or path is None
        original = (
            patch.object(Requests, "__init__", input_only)
            if not setup and not path
            else nullcontext()
        )
        assert not (profile and setup)
        first = profile["ids"]["client_new"][0] if profile else 1
        with seeded(path, seed, first), original:
            super().__init__(tables, path)
        m = self.m
        if profile:
            self.install(profile, path)
        assert not m.writes
        m.writes = Sink(self)
        (tick,) = (p for p in LinuxOracle.buckets(m, m.client + 16, 56) if m.rq(p) == 0)
        self.keys = m.rq(tick + 40), m.rq(tick + 48)
        outer = m.rq(m.client + 48), m.rq(m.client + 56)
        assert outer == (seed, 45678), outer
        if not path:
            expected = (
                [(1, "game_state_info_event"), (2, "chat_message_event")]
                if setup
                else []
            )
            assert m.prior_subscribers == expected
            assert m.client_first == len(expected) + first
            assert m.first_keys == [1], m.first_keys
            assert m.table_trace[:5] == [
                0x515BA4,
                "client",
                0x3E6274,
                0x47B5C4,
                0x3D4D22,
            ]
        assert self.keys == (seed + 4, 45678), self.keys
        self.ids = [m.u32(p) for p in LinuxOracle.buckets(m, tick + 8, 24)]
        ids = [x + first - 1 + 2 * setup for x in (3, 37, 50, 51, 54, 60)]
        if profile:
            ids.append(self.extra_tick)
        assert sorted(self.ids) == ids, self.ids
        self.frames = frames
        self.text = text
        self.steps = []
        self.sites = {}
        self.callback = None
        self.enqueuing = None
        self.after_defer = False
        add = m.pick("::GraphwarEventQueue>::add_event") if path else 0x3D3530
        forward = m.pick(TCP + "forward_event") if path else 0x459690
        trace(m, add, self.put)
        trace(m, forward, self.send_event)
        assert m.bufs == {FD: b""}
        m.bufs = Notices(self)
        original = m.log

        def watch(*op):
            if op[0] == "defer":
                assert op == ("defer", "force_update_cb")
                self.after_defer = True
                self.mark("D")
            original(*op)

        m.log = watch
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.pop, begin=m.queue + 48, end=m.queue + 48)
        self.remote = Marked(lambda row: self.mark("W") if row[1] == 30 else None)
        self.polls = Marked(lambda n: self.mark("P"))
        m.uc.ctl_flush_tb()

    def install(self, profile, path):
        m = self.m
        addr = m.ident if path else 0x9C10C0
        assert m.u32(addr) == profile["ids"]["recorder_new"][0], (m.u32(addr), path)
        tag = (
            m.pick("::GraphwarEventHandler>::subscribe_to_event") if path else 0x3D38F0
        )
        # As in event_pump_pair, register actual handler entries via the guest.
        # The body of each external subscriber only records its ID and event.
        observer = m.alloc(16)
        vt = m.alloc(40)
        m.wr(observer, b"\xc3")
        m.wr(vt, struct.pack("<5Q", 0, 8, 8, 0, observer))
        self.echo = []

        def observe(u, pc, n, _):
            number = m.u32(u.reg_read(DI))
            kind = m.rq(u.reg_read(SI)) - (1 << 63)
            self.echo.append((self.n, number, kind))
            if number == self.extra_tick:
                assert kind == 0
                self.mark("T")

        m.uc.hook_add(UC_HOOK_CODE, observe, begin=observer, end=observer)
        for k in ("recorder_new", "resubscribe"):
            for i, label in zip(profile["ids"][k], profile["labels"][k], strict=True):
                assert i == m.u32(addr)
                name = label.encode()
                b = m.alloc(len(name))
                m.wr(b, name)
                data = m.alloc(8)
                m.wr(data, struct.pack("<Q", i))
                m.invoke(tag, m.client + 8, b, len(name), data, vt)
                if label == "tick_event":
                    self.extra_tick = i
                assert m.u32(addr) == i + 1
        assert m.u32(addr) == profile["ids"]["accept"][0]

    def mark(self, s):
        self.steps.append((self.n, s))

    def event(self, p):
        m = self.m
        tag = m.rq(p) - (1 << 63)
        if tag == 32:
            assert m.u32(p + 8) == 232
            return "C"
        if tag == 34:
            n = m.rq(p + 24)
            assert n in (0, len(self.text))
            text = m.rd(m.rq(p + 16), n) if n else b""
            return {(229, b""): "A", (232, self.text): "B"}[m.u32(p + 32), text]
        return None

    def pending(self):
        m = self.m
        assert m.rq(m.queue + 72) == 0 and m.rd(m.queue + 80, 1) == b"\0"
        cap, ptr, head, n = struct.unpack("<4Q", m.rd(m.queue + 24, 32))
        assert n <= cap
        values = (self.event(ptr + (head + i) % cap * 72) for i in range(n))
        return [v for v in values if v]

    def put(self, u):
        m = self.m
        p = u.reg_read(SI)
        assert u.reg_read(DI) == m.queue + 24
        name = self.event(p)
        if name:
            assert self.pending() == (["B"] if name == "C" else [])
            assert name not in self.sites
            self.sites[name] = m.rq(u.reg_read(SP))
            assert self.enqueuing is None
            self.enqueuing = name

    def pop(self, u, kind, p, size, new, _):
        m = self.m
        assert p == m.queue + 48 and size == 8
        if new == m.rq(p) + 1:
            if self.after_defer:
                # Cut.ui checks the serialized single pending event after FORCE.
                assert new == 1 and self.pending() == []
                if self.enqueuing is None:
                    # E.g. Rust 1.96.0 inlines the append into update_function.
                    assert self.player
                    addr = u.reg_read(IP)
                    owner = max((pc, s) for pc, s in m.symbols if pc <= addr)
                    assert owner[1].endswith(
                        "::GraphwarGameClient>::update_function"
                    ), (hex(addr), owner)
                    self.sites["A"] = addr
                    self.enqueuing = "A"
                assert self.enqueuing == "A"
                self.after_defer = False
            if self.enqueuing:
                self.mark("+" + self.enqueuing)
                self.enqueuing = None
            return
        assert new + 1 == m.rq(p)
        # The guest advances the head before reducing the length.
        cap, base, head, n = struct.unpack("<4Q", m.rd(m.queue + 24, 32))
        assert 0 < n <= cap and head < cap and size == 8
        name = self.event(base + 72 * ((head - 1) % cap))
        if name:
            self.mark("-" + name)

    def send_event(self, u):
        m = self.m
        name = self.event(u.reg_read(SI))
        assert name and self.pending() == (["C"] if name == "B" else [])
        entry = (u.reg_read(DI), m.rq(u.reg_read(SP)))
        if self.callback is None:
            self.callback = entry
        assert self.callback == entry
        self.mark(">" + name)
        m.writes.start(u, name)

    def inspect(self, params):
        self.wait = params[0]
        return self.finish(self.exercise(*params))

    def finish(self, turns):
        assert self.m.writes.active is None
        assert not self.pending()
        assert len(self.sites) == 3 and self.enqueuing is None and not self.after_defer
        if not self.player:
            assert self.sites == dict(A=0x516E0F, B=0x478CFE, C=0x478D37)
            assert self.callback[1] == 0x3D16B5
        if hasattr(self, "extra_tick"):
            assert [n for n, k in self.steps if k == "T"] == list(range(1, 6))
            assert [i for _, i, k in self.echo if k == 0] == [self.extra_tick] * 5
        return turns, self.steps, self.m.writes.parts


class Marked(list):
    def __init__(self, func):
        super().__init__()
        self.func = func

    def append(self, row):
        self.func(row)
        super().append(row)


def inspect(steps, turns, frames=FRAME):
    assert len(turns) == 5
    for mark in ("+", "-", ">", "!"):
        assert sorted(s[1] for _, s in steps if s.startswith(mark)) == ["A", "B", "C"]
    assert [(t, ">" + s[1]) for t, s in steps if s.startswith("!")] == [
        (t, s) for t, s in steps if s.startswith(">")
    ]
    expected = []
    for tick in range(1, 6):
        expected.append(
            b"".join(frames[s[1]] for t, s in steps if t == tick and s.startswith("!"))
        )
    assert turns == expected
    plain = [s for _, s in steps]
    assert sorted(t for t, _ in steps) == [t for t, _ in steps]
    assert plain.count("D") == plain.count("R") == plain.count("W") == 1
    assert (
        plain.index("R") + 1 == plain.index("W") < plain.index("D") < plain.index("+A")
    )
    assert plain.index("+C") == plain.index("+B") + 1
    for name in "ABC":
        assert plain.index("+" + name) < plain.index("-" + name)
        assert plain.index("-" + name) + 1 == plain.index(">" + name)
        assert plain.index("!" + name) == plain.index(">" + name) + 1
    assert plain.index("!B") + 1 == plain.index("-C")
    assert [s[1] for s in plain if s.startswith("+")] == [
        s[1] for s in plain if s.startswith("!")
    ]
    return tuple((n, s) for n, s in steps if s in ("R", "W") or s.startswith("!"))


def run(path, tables, *, setup=False, profile=None):
    for case in ("one_read", "split_group", "split_slow", "late_input"):
        params = CASES[case]
        outputs = []
        hidden = []
        callbacks = []
        for seed in (1, 4):
            c = Capture(tables, path, seed, setup=setup, profile=profile)
            turns, steps, chunks = c.inspect(params)
            projection = inspect(steps, turns)
            outputs.append((turns, projection, chunks))
            callbacks.append((c.keys, c.ids, getattr(c, "echo", []), steps))
            order = " ".join(f"{t}{s}" for t, s in steps)
            print(case, c.keys, c.ids, len(chunks), order, flush=True)
            if case == "split_group":
                hidden.append([s for t, s in steps if t == 4])
            del c
            gc.collect()
        assert outputs[0] == outputs[1]
        if hidden and not profile:
            assert sorted(hidden) == [
                [
                    "P",
                    "+B",
                    "+C",
                    "R",
                    "W",
                    "-B",
                    ">B",
                    "!B",
                    "-C",
                    ">C",
                    "!C",
                    "D",
                    "+A",
                ],
                [
                    "R",
                    "W",
                    "P",
                    "+B",
                    "+C",
                    "-B",
                    ">B",
                    "!B",
                    "-C",
                    ">C",
                    "!C",
                    "D",
                    "+A",
                ],
            ]
        # Check the internal sequence too. Equal completed writes do not
        # identify which subscriber ran first during the fourth Tick.
        yield (outputs[0], callbacks)


def sweep(path, tables, profile):
    """Compare bucket order to three independently observed events in Tick 4."""
    counts = Counter()
    observed = []
    first = None
    for seed in range(1, 65):
        c = Capture(tables, path, seed, profile=profile)
        writes, steps, chunks = c.inspect(CASES["split_group"])
        wire = writes, inspect(steps, writes), chunks
        if first is None:
            first = wire
        assert wire == first, seed
        # R is the final read of WaitingForFunctions, P the worker poll,
        # and T the additional Tick observer from UI registration.
        order = "".join(s for t, s in steps if t == 4 and s in ("P", "T", "R"))
        ids = profile["ids"]["client_new"]
        names = {ids[2]: "R", ids[59]: "P", c.extra_tick: "T"}
        assert sorted(order) == ["P", "R", "T"]
        assert order == "".join(names[i] for i in c.ids if i in names), (
            seed,
            c.ids,
            order,
        )
        counts[order] += 1
        observed.append((c.keys, c.ids, c.echo, steps))
        del c
        gc.collect()
    assert any(k.index("R") < k.index("P") for k in counts)
    assert any(k.index("R") > k.index("P") for k in counts)
    print(
        "64 controlled seeds",
        profile["case"],
        profile["target"],
        dict(sorted(counts.items())),
        flush=True,
    )
    return first, observed


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, nargs="+", required=True)
    ap.add_argument(
        "--observed",
        type=Path,
        required=True,
        help="local output of turn_registration_scene.py",
    )
    ap.add_argument(
        "--sweep",
        action="store_true",
        help="also vary 64 client keys on the first observed profile",
    )
    args = ap.parse_args()
    if not __debug__:
        ap.error("Run without -O")
    assert (
        sha256((REF_DIR / "game/libgraphwarrust.so").read_bytes()).hexdigest() == SHA256
    )
    if set(player_elf_machines(args.player).values()) != {62}:
        ap.error("expected Linux x86-64 player libraries")
    reg = registrations()
    reference = list(run(None, reg))
    with_setup = list(run(None, reg, setup=True))
    for (wire, plain), (check, prior) in zip(reference, with_setup, strict=True):
        assert wire == check
        for (keys, ids, _, _), (same, earlier, _, _) in zip(plain, prior, strict=True):
            assert keys == same
            assert sorted(earlier) == sorted(i + 2 for i in ids)
    assert all(
        a[-1] != b[-1] for a, b in zip(reference[1][1], with_setup[1][1], strict=True)
    )
    observed = []
    profiles = load_profiles(args.observed)
    for profile in profiles:
        with_extra = list(run(None, reg, profile=profile))
        assert all(a[0] == b[0] for a, b in zip(reference, with_extra, strict=True))
        observed.append(with_extra)
    if args.sweep:
        baseline = sweep(None, reg, profiles[0])
        assert baseline[0] == reference[1][0]
    for path in args.player:
        assert list(run(path, reg)) == reference
        if args.sweep:
            assert sweep(path, reg, profiles[0]) == baseline
        for profile, controls in zip(profiles, observed, strict=True):
            assert list(run(path, reg, profile=profile)) == controls
        print("PASS", path.name, sha256(path.read_bytes()).hexdigest())

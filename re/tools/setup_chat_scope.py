#!/usr/bin/env python3
"""Check hidden setup chat redraws and the lifetimes of their three module borrows.

The Linux reference runs its original subscriber and process wrapper. Player
builds receive the same synthetic messages via the boxed callback, as in
setup_chat_payload.py. The renderer is stubbed. No connection or filesystem
save is opened. --previous and --loans name controls, not alternative passes.
"""

import argparse
import struct
from pathlib import Path
from unittest.mock import patch

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP

from linux_oracle import REF_DIR, LinuxOracle, emu
from player_machine import DI, DX, SI
from setup_chat_payload import HIGH, Chat, Reference, rows
from setup_pair import eq


def add(pid, cid):
    return {"PlayerInfo": dict(player_id=pid, connection_id=cid)}


def name(pid, value):
    return {"NameInfo": dict(entity_id=pid, name=value)}


def color(pid, r):
    return {"ColorInfo": dict(entity_id=pid, color=dict(r=r, g=33, b=79))}


def message(cid, text):
    return {"ChatMessage": dict(entity_id=cid, message=text)}


def removed(pid):
    return {"EntityRemoved": dict(entity_id=pid)}


def frames():
    yield (
        800,
        [
            add(7, 5),
            color(7, 17),
            name(7, "First"),
            add(40, 5),
            color(40, 201),
            name(40, "Second"),
            add(16, 9),
            name(16, "NoColor"),
            add(22, 8),
            color(22, 10),
        ],
    )
    yield 1000, [message(8, "a"), message(10, "b"), message(5, "c"), message(9, "d")]
    yield 1200, [name(7, "Renamed"), name(22, "Ready"), name(16, "Changed")]
    yield 999.99993896484375, [message(5, "e")]
    yield 1000, [removed(7)]
    yield 1000, [message(5, "f")]
    yield 1001, [removed(40), message(5, "g")]
    yield 1280, [add(22, 5)]
    yield 1280, [message(5, "h")]


def expected(role, previous, actual, players, colors):
    """Generate the ordered markers for one redraw, independent of PC and bucket order."""
    whole = role == "previous"
    early = role != "player"
    seq = ["dirty", "width", "clear", "P+", "N+", "C+"]
    if whole:
        seq += ["p+", "n+"]
    seq.append("c+")
    for i in reversed(range(len(actual))):
        cid, cached, _ = actual[i]
        ids = sorted(p for p, c in players.items() if c == cid)
        pid = ids[0] if ids else None
        old = previous[i][1] if i < len(previous) else None
        if not whole:
            seq += ["p+", "p-"]
            if ids and old is None:
                seq += ["n+", "n-"]
        drop = [("free", ids)] if ids else []
        rgb = [("rgb", pid)] if pid in colors else []
        if whole:
            seq += drop
        if early:
            seq += rgb
        if cached is not None and (not ids or rgb):
            seq += ["font", "outline"]
            if not early:
                seq += rgb
            seq += ["color", "pop", "color"] + ["pop"] * 4
        if not whole:
            seq += drop
    seq.append("c-")
    if whole:
        seq += ["n-", "p-"]
    return seq + ["C-", "N-", "P-"]


class Watch:
    def __init__(self, path, trace):
        self.trace = trace
        self.alter = False
        self.orig = path is None
        with patch.object(emu, "SO", str(REF_DIR / "game/libgraphwarrust.so")):
            self.run = run = Reference() if self.orig else Chat(path)
        self.m = m = run if self.orig else run.m
        self.none = HIGH if self.orig else run.none
        self.refs = (
            (run.players, run.names, run.colors)
            if self.orig
            else tuple(m.manager(k + "_manager") - 24 for k in ("player", "name", "color"))
        )
        self.active = False
        self.markers = []
        self.dirty = run.scene + 0x1F3
        self.slots = {
            p + off: k
            for p, key in zip(self.refs, "PNC")
            for off, k in ((0, key), (16, key.lower()))
        }
        for addr in [*self.slots, self.dirty]:
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=addr, end=addr)
        funcs = m.hook_funcs if self.orig else m.hooks
        for pc, method, mark in (
            (0x8925F0, "Control>::get_size", "width"),
            (0x8B2F10, "RichTextLabel>::clear", "clear"),
            (0x8B2450, "RichTextLabel>::push_font_size", "font"),
            (0x8B29D0, "RichTextLabel>::push_outline_color", "outline"),
            (0x8B21A0, "RichTextLabel>::push_color", "color"),
            (0x8B2C80, "RichTextLabel>::pop", "pop"),
        ):
            site = pc if self.orig else m.pick("::" + method)
            funcs[site] = lambda u, k=mark, cb=funcs[site]: self.record(k) or cb(u)
        if self.orig:
            eq(m.rq(0x9BA5A0), 0x528070)
            m.trace(0x528070, lambda u, _: self.free(u))
        else:
            pc = m.pick("__rustc::__rust_dealloc")
            old = funcs[pc]
            funcs[pc] = lambda u: self.free(u) or old(u)
        m.uc.ctl_flush_tb()

    def record(self, marker):
        if self.active:
            if self.trace:
                print(hex(self.m.uc.reg_read(UC_X86_REG_RIP)), marker)
            self.markers.append(marker)
            # Test only: change one channel in guest memory after the last
            # outline stub. This is not a legal mutation under a shared borrow.
            if marker == "outline" and self.alter:
                a = self.colors[7] + 4
                eq(self.m.rd(a, 3), bytes([17, 33, 79]))
                self.m.wr(a, bytes([241]))
                self.alter = False

    def store(self, u, _, addr, n, value, data):
        if addr == self.dirty:
            if not value:
                eq((n, self.m.rd(addr, 1), self.active), (1, b"\1", False))
                self.active = True
                self.record("dirty")
                self.players = {
                    self.m.u32(p): self.m.u32(p + 4)
                    for p in LinuxOracle.buckets(self.m, self.refs[0] + 48, 8)
                }
                self.sizes = [
                    n
                    for cid, _, _ in reversed(self.entries())
                    if (n := list(self.players.values()).count(cid))
                ]
            return
        if self.active:
            delta = value - self.m.rq(addr)
            assert n == 8 and delta in (-1, 1)
            self.record(self.slots[addr] + ("+" if delta > 0 else "-"))

    def free(self, u):
        if not self.active or u.reg_read(DX) != 4:
            return
        # Each occupied row allocates one Vec<u32> and owns it until the drop.
        n = self.sizes.pop(0)
        assert u.reg_read(SI) >= 4 * n
        data = self.m.rd(u.reg_read(DI), n * 4)
        self.record(("free", sorted(struct.unpack(f"<{n}I", data))))

    def read_rgb(self, u, _, addr, n, value, p):
        if not self.active:
            return
        k = self.m.u32(p)
        assert k in self.colors
        self.record(("read", k, addr - p, n))

    def watch_colors(self):
        self.colors = {}
        for p in LinuxOracle.buckets(self.m, self.refs[2] + 48, 8):
            self.colors[self.m.u32(p)] = p
            self.m.uc.hook_add(UC_HOOK_MEM_READ, self.read_rgb, p, begin=p + 4, end=p + 6)
        eq(sorted(self.colors), [7, 22, 40])
        self.m.uc.ctl_flush_tb()

    def entries(self):
        return rows(self.m, self.run.scene, self.none)

    def clear(self):
        run = self.run
        was = self.entries()
        if self.orig:
            run.draw.clear()
            run.record, run.slot = {"icons": []}, 0
            run.invoke_sparse(0x4C1AE0, run.scene, run.loader + 24)
            eq(run.draw[0], ("ChatBox", 0))
        else:
            run.ops = []
            run.call(
                self.m.pick("::GraphwarSetupControl>::clear_state"), run.scene, run.loader + 24
            )
            eq(run.ops, [["clear"]])
        eq(self.entries(), was)
        eq(self.m.rd(self.dirty, 1), b"\0")

    def step(self, width, events, role):
        run = self.run
        before = self.entries()
        dirty = any("ChatMessage" in ev for ev in events)
        self.markers = []
        if self.orig:
            run.forms = []
            row = run.frame("chat", *events, width=width, visible=False)
            got, ops = self.entries(), row["ops"]
            eq(row["dirty"], dirty)
        else:
            got, ops = run.frame(events, width)
            eq(ops[:2] if dirty else ops, [["size"], ["clear"]] if dirty else [])
            ops = ops[2:]
        eq(self.active, dirty)
        self.active = False
        eq([self.m.rq(rc + 16) for rc in self.refs], [0, 0, 0])
        if dirty:
            assert not self.sizes
            want = expected(role, before, got, self.players, self.colors)
            eq(normal(self.markers), want)
        else:
            eq((self.markers, ops, got), ([], [], before))
        return got, ops


def normal(markers):
    """Count all three channel bytes. An RGB read must not straddle a callback."""
    out, seen = [], []
    for m in markers:
        if isinstance(m, tuple) and m[0] == "read":
            _, pid, off, n = m
            if not seen:
                out.append(("rgb", pid))
            eq(out[-1], ("rgb", pid))
            seen.extend(range(off, off + n))
        else:
            if seen:
                eq(sorted(seen), [4, 5, 6])
                seen.clear()
            out.append(m)
    assert not seen
    return out


def bits(x):
    return struct.unpack("<I", struct.pack("<f", x / 255))[0]


def negative(path, role, original):
    w = Watch(path, False)
    seed, chat, *_ = frames()
    eq(w.step(*seed, role), ([], []))
    w.watch_colors()
    w.alter = True
    got, ops = w.step(*chat, role)
    assert not w.alter
    eq(got, original[1][0])
    changed = [op.copy() for op in original[1][1]]
    first = next(op for op in changed if op[0] == "color")
    eq(first[1], bits(17))
    first[1] = bits(241)
    eq(ops, changed if role == "player" else original[1][1])
    # A single change in each dimension must fail even if all text still matches.
    current = normal(w.markers)
    expected_row = expected(role, [], got, w.players, w.colors)
    eq(current, expected_row)
    for marker in ("p-", "n-", "c-", ("free", [7, 40]), ("rgb", 7)):
        bad = current.copy()
        bad.remove(marker)
        try:
            eq(bad, expected_row)
        except AssertionError:
            continue
        raise AssertionError(("missed deletion", marker))
    print(
        "synthetic outline change",
        "read" if role == "player" else "not read",
        "and rejected five missing markers",
    )


def run(path, role, args):
    w = Watch(path, args.trace)
    result, marks = [], []
    for i, (width, events) in enumerate(frames()):
        if i == 2:
            w.clear()
        got, ops = w.step(width, events, role)
        if i == 0:
            w.watch_colors()
        marks.extend(normal(w.markers))
        result.append((got, ops))
        if args.trace:
            print(i, got, [o[1] for o in ops if o[0] in ("font", "append")])
    print(
        role,
        "frames",
        len(result),
        "dirty",
        marks.count("dirty"),
        "player/name/color loans",
        *(marks.count(k + "+") for k in "pnc"),
        "vector drops",
        sum(m[0] == "free" for m in marks),
        "RGB reads",
        sum(m[0] == "rgb" for m in marks),
        "lines",
        marks.count("font"),
    )
    eq([len(got) for got, _ in result], [0, 4, 4, 5, 5, 6, 7, 7, 8])
    eq(
        [[o[1] for o in ops if o[0] == "font"] for _, ops in result],
        [[], [20], [], [19] * 3, [], [20] * 4, [20] * 4, [], [25] * 6],
    )
    eq(
        [n for _, n, _ in result[-1][0]],
        ["Ready", None, "First", "NoColor", "Renamed", "Second", "Ready", "Ready"],
    )
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    for k in ("previous", "loans", "player"):
        ap.add_argument("--" + k, action="append", type=Path, default=[])
    ap.add_argument("--negative", action="store_true")
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    original = run(None, "player", args)
    if args.negative:
        negative(None, "player", original)
    for role in ("previous", "loans", "player"):
        for path in getattr(args, role):
            eq(run(path, role, args), original)
            if args.negative:
                negative(path, role, original)


if __name__ == "__main__":
    main()

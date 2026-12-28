#!/usr/bin/env python3
"""Compare saved paths, feedback construction and media deadlines in Linux.

Execute the INode::process media prefix with distinct instants. Hook the engine,
encoder, panel, replay and clock boundaries. Keep real guest String cloning,
error formatting, deadline addition, RefCell checks, stores and branch order.
The writer and append_debug_text stubs only establish what entered each call.
Use --previous for the borrowed MP4 path and eager error-formatting build.
"""

import argparse
import struct
from pathlib import Path
from typing import NamedTuple

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from media_frame_paths import NOT_FOUND, FrameProbe
from owner_drop_oracle import player_image
from screenshot_lifetime import Probe, words, equal, IP, SI, DI, DX, SP, MASK, CX


ADD = "<std::time::Instant as core::ops::arith::Add<core::time::Duration>>::add"
CLONE = "<alloc::string::String as core::clone::Clone>::clone"
NOW = (100, 99)
LATER = (103, 100)
LAST = (103, 101)


class Case(NamedTuple):
    label: str
    mode: str
    fail: bool = False
    panel: bool = True
    screen: bool = True
    delay: int | None = None
    wait: bool = False
    old_ns: int | None = None


def cases():
    for mode in ("image", "summary", "clip"):
        for fail in (False, True):
            for panel in (False, True):
                yield Case(
                    f"{mode}-{'err' if fail else 'ok'}-panel{int(panel)}", mode, fail, panel
                )
        yield Case(mode + "-missing-screen", mode, screen=False)
    yield Case("waiting", "image", wait=True)
    yield Case("replace", "image", old_ns=98)
    yield Case("on-boundary", "idle", old_ns=99)
    yield Case("expired", "idle", old_ns=98)
    yield Case("after-boundary", "idle", old_ns=100)
    yield Case("summary-after-expiry", "summary", fail=True, old_ns=98)
    yield Case("summary-no-panel-retains", "summary", panel=False, old_ns=100)
    yield Case("summary-wait", "summary", wait=True)
    yield Case("clip-replaces", "clip", old_ns=100)
    yield Case("clip-only-waiting", "clip", wait=True, delay=1)
    yield Case("summary-from-clip", "clip", delay=1)
    yield Case("png-then-clip", "clip", delay=0)
    yield Case("two-errors", "clip", fail=True, delay=0)


class Flow(FrameProbe):
    def __init__(self, path, trace):
        self.verbose = trace
        if path and any(
            n.endswith("::GraphwarVideoWriter>::new") for _, n in player_image(path)[1]
        ):
            super().__init__(path)
        elif path:
            Probe.__init__(self, path)
        else:
            Probe.__init__(self, None)
            self.enable_original_video()
        self.video = self.hi != self.root
        self.sites = {}
        # The host and non-generic writer use a simple ErrorKind. The
        # previous generic writer returns an owned error string instead.
        self.direct = False
        m = self.m
        for slot, name, callback in (
            (0x9BA718, "alloc::fmt::format::format_inner", self.fmt),
            (0x9BA8F0, CLONE, self.clone),
            (0x9BA900, ADD, self.deadline),
        ):
            pc = m.rq(slot) if self.original else m.one(name)
            m.uc.hook_add(UC_HOOK_CODE, callback, begin=pc, end=pc)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=self.hi + 0xC8, end=self.hi + 0xDB)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=self.hi + 0x202, end=self.hi + 0x202)
        m.uc.ctl_flush_tb()

    def enable_original_video(self):
        # Continue through both writer gates, stopping before the button channel.
        m = self.m
        m.uc.hook_add(UC_HOOK_CODE, self.stop, begin=0x3A6A16, end=0x3A6A16)
        self.backend, self.audio, self.container, self.ticks = [m.alloc(0x500) for _ in range(4)]
        hooks = {
            0x9BA910: lambda u: m.wr(u.reg_read(DI), bytes(16)),
            0x9BA918: lambda u: 1,
            0x9BA920: lambda u: 0,
            0x9BA928: lambda u: 5,
            0x9BA9A0: lambda u: 1,
            0x9BA9A8: lambda u: self.note("bus_mute", u.reg_read(DX)),
        }
        for slot, cb in hooks.items():
            self.hook(m.rq(slot), cb)
        for pc, cb in {
            0x4F0E20: lambda u: self.note("add"),
            0x4F0610: self.save_ref,
            0x3B7860: self.drop_writer,
            0x46AA50: lambda u: self.ticks,
            0x406A50: lambda u: 0,
            0x4DD070: lambda u: 1,
        }.items():
            self.hook(pc, cb)

    def stop(self, u, *args):
        if self.original and u.reg_read(IP) == 0x3A619C:
            return
        super().stop(u, *args)

    def check_path(self, slot):
        m = self.m
        if slot in m.blocks:
            # Borrowed slice, only expected in an earlier player.
            assert self.copied is None
            self.source = slot
            self.record("writer-str")
        else:
            assert self.copied is not None
            self.check_copy(slot)
            self.record("writer-string")

    def check_copy(self, slot):
        m = self.m
        ptr = m.rq(slot + 8)
        assert ptr != self.source and ptr in m.blocks and self.source in m.blocks
        n = m.rq(slot + 16)
        assert n == self.source_size and n > 0
        assert m.blocks[ptr] == (m.rq(slot), 1) and n <= min(
            m.blocks[ptr][0], m.blocks[self.source][0]
        )
        equal(m.rd(ptr, n), m.rd(self.source, n), "copied path")

    def save_writer(self, u):
        self.direct = False
        self.check_path(u.reg_read(DX))
        return super().save_writer(u)

    def save_video(self, u):
        self.direct = True
        self.check_path(u.reg_read(SI))
        return super().save_video(u)

    def save_direct(self, u):
        self.direct = True
        self.check_path(u.reg_read(SI))
        return super().save_direct(u)

    def save_ref(self, u):
        m = self.m
        assert u.reg_read(DI) == self.root + 0xC8
        self.check_path(u.reg_read(SI))
        self.note("save", self.rust(u.reg_read(SI)))
        if not self.failed:
            return 0
        if self.direct:
            return NOT_FOUND
        # io::Error::other(String), corresponding to the player's writer stub.
        text = b"test error"
        n = len(text)
        buf = m.new(n, 1)
        holder = m.new(24, 8)
        error = m.new(24, 8)
        m.wr(buf, text)
        m.wr(holder, words(n, buf, n))
        m.wr(error, words(holder, 0x96A580, 40))
        return error + 1

    def fmt(self, u, *unused):
        raw = self.m.rd(u.reg_read(SI), 24)
        if raw.startswith(b"\x13Error saving image "):
            self.record("error-png")
        if raw.startswith(b"\x12Error saving clip "):
            self.record("error-mp4")

    def clone(self, u, *unused):
        text = self.rust(u.reg_read(SI))
        assert text.endswith((".png", ".mp4"))
        self.source = self.m.rq(u.reg_read(SI) + 8)
        self.source_size = len(text.encode())
        if text.endswith(".png") and self.png is not None:
            equal(self.source, self.png, "saved PNG clone source")
        self.copied = u.reg_read(DI)
        self.record("clone-" + text[-3:])

    def deadline(self, u, *unused):
        now = (u.reg_read(DI), u.reg_read(SI) & 0xFFFFFFFF)
        equal(self.calls[-1][0], ("instant", now), "deadline start")
        equal((u.reg_read(DX), u.reg_read(CX) & 0xFFFFFFFF), (3, 0), "duration")
        self.sites[self.case].append(self.m.rq(u.reg_read(SP)))
        self.record("add-three", now)

    def store(self, u, kind, ptr, n, value, data):
        off = ptr - self.hi
        value &= (1 << (8 * n)) - 1
        if (off, n, value) == (0xD8, 4, self.ns_none):
            value = None
        self.record("store", off, n, value)

    def source_pointer(self, u):
        # Unlike the Rust debug sink, inline save_png dispatch may have already
        # converted the borrowed str to a Godot string at the interception point.
        ptr = u.reg_read(SI)
        data = self.m.blocks.get(ptr)
        return ptr if data and 0 < u.reg_read(DX) <= data[0] else None

    def record(self, *call):
        m = self.m
        if call[0] == "png":
            self.png = self.source_pointer(m.uc)
        if call[0] == "debug":
            slot = m.uc.reg_read(SI)
            if call[1].endswith(".png"):
                if self.copied is not None:
                    self.check_copy(slot)
                elif self.png is not None:
                    equal(m.rq(slot + 8), self.png, "old PNG move")
            if call[1].endswith(".mp4"):
                equal(m.rq(slot + 8), self.source, "original path to panel")
        writer = self.video and m.rq(self.root + 0xC8) != (1 << 63 if self.original else MASK)
        loan = m.rq(self.panel + 16)
        summary = m.rd(self.hi + 0x202, 1)[0]
        self.calls.append((call, loan, self.control(), writer, summary))
        if self.verbose:
            pc = m.uc.reg_read(IP) if call[0] == "store" else m.rq(m.uc.reg_read(SP))
            print(f"{pc:#x}", call, hex(loan), self.calls[-1][2:])

    def run(self, case):
        self.case = case
        self.sites[case] = []
        m, h = self.m, self.hi
        self.reset(error=13 if case.fail else 0, panel=case.panel, screen=case.screen)
        self.failed = case.fail
        self.png = self.copied = self.source = None
        self.tick = 105
        if self.video:
            m.wr(self.backend, bytes(0x500))
            m.wr(self.audio, bytes(0x200))
            m.wr(self.audio + 0xE9, b"\1")
            m.wr(self.backend + 24, words(1, 13))
            m.wr(self.backend + 0x70, words(self.tick))
            m.wr(self.backend + 0x1F8, words(1))
            m.wr(h + 0x168, words(self.backend))
            m.wr(h + 0x1F0, words(self.audio))
            if self.original:
                m.wr(self.backend + 0x238, words(self.container))
                m.wr(self.container, words(5, 1, 0))
                m.wr(self.ticks, words(9, 1, 0))
                m.wr(self.ticks + 0x58, words(self.tick))
            if case.mode in ("summary", "clip"):
                m.wr(self.root + 0xC8, words(0))
        delay = 0 if case.mode in ("image", "summary") else case.delay
        m.wr(h + 0xC8, struct.pack("<II", int(delay is not None), delay or 0))
        if case.old_ns is not None:
            m.wr(h + 0xD0, struct.pack("<QI", 100, case.old_ns))
        m.wr(h + 0x1FC, struct.pack("<I", self.tick))
        m.wr(h + 0x202, bytes([case.mode == "summary", case.wait]))
        return self.step((NOW, LATER, LAST))


def validate(c, row, previous):
    ops = [op[0] for op, *_ in row.calls]
    for i, (op, loan, ctl, writer, summary) in enumerate(row.calls):
        name = op[0]
        if name in ("error-png", "error-mp4"):
            assert c.fail
            equal(loan, 0 if previous else MASK, "error formatting borrow")
            if previous:
                if name == "error-mp4":
                    assert writer and ops[i + 1] == "drop"
                else:
                    equal(ops[i + 1], "clear" if c.panel else "release", "early PNG error")
            else:
                assert c.panel and ops[i - 1] == "clear" and ops[i + 1] == "debug"
        elif name == "clone-png":
            assert not previous and not c.fail and c.panel
            assert ops[i - 1] == "clear" and ops[i + 1] == "debug" and loan == MASK
        elif name == "clone-mp4":
            assert not previous and writer and not loan
            equal(ops[i + 1 : i + 3], ["writer-string", "save"], "writer copy")
        elif name == "add-three":
            assert loan == 0
            sec, ns = op[1]
            equal(
                [a for a, *_ in row.calls[i + 1 : i + 3]],
                [("store", 0xD0, 8, sec + 3), ("store", 0xD8, 4, ns)],
                c.label,
            )
        elif name == "enable":
            assert ops[i - 3] == "add-three" and loan == MASK
            sec, ns = row.calls[i - 3][0][1]
            equal(ctl.deadline, (sec + 3, ns), c.label)
    for ext, kind in (("png", "png"), ("mp4", "save")):
        count = ops.count(kind)
        expected = int(c.fail and (previous or c.panel)) * count
        equal(ops.count("error-" + ext), expected, (c.label, "format", ext))
        expected = 0 if previous else count * int(ext == "mp4" or (not c.fail and c.panel))
        equal(ops.count("clone-" + ext), expected, (c.label, "copies", ext))
    equal(ops.count("writer-str"), int(previous) * ops.count("save"), c.label)
    equal(ops.count("writer-string"), int(not previous) * ops.count("save"), c.label)
    screenshot = (c.mode == "image" and not c.wait) or (c.mode == "clip" and c.delay == 0)
    expected = int(screenshot) + c.panel * ops.count("save")
    equal(ops.count("add-three"), expected, c.label)
    equal(ops.count("enable"), int(c.panel) * expected, c.label)
    if c.label in ("png-then-clip", "two-errors"):
        equal(row.after.deadline, (106, 101), "overlapping saves")
    if c.label == "expired":
        equal(row.after.deadline, None, c.label)
    if c.label == "on-boundary":
        equal(row.after.deadline, NOW, c.label)


def projection(row):
    # Compare previous builds separately; require exactly the differences above.
    skip = {"error-png", "error-mp4", "clone-png", "clone-mp4", "writer-str", "writer-string"}
    return row._replace(calls=[event for event in row.calls if event[0][0] not in skip])


def partitions(sites):
    """Compare the call-site partition, independent of image addresses."""
    groups = {}
    for case, pcs in sites.items():
        for i, pc in enumerate(pcs):
            groups.setdefault(pc, []).append((case.label, i))
    return {tuple(group) for group in groups.values()}


def run(path, trace, reference=None, previous=False, split=False):
    p = Flow(path, trace)
    rows = {}
    alternative = Flow(None, False) if p.video and path else None
    if alternative:
        alternative.direct = True
    for c in cases():
        if not p.video and c.mode not in ("idle", "image"):
            continue
        if trace:
            print(c.label)
        row = rows[c] = p.run(c)
        validate(c, row, previous)
        if c.fail and p.direct and any(op[0] == "save" for op, *_ in row.calls):
            assert any(" = Err(Kind(NotFound))." in line for line in row.logs), row.logs
        if reference:
            wanted = (
                alternative.run(c)
                if alternative and p.direct and c.fail and c.mode in ("clip", "summary")
                else reference[0][c]
            )
            if previous:
                row, wanted = map(projection, (row, wanted))
            equal(row, wanted, c.label)
    pcs = {pc for seq in p.sites.values() for pc in seq}
    if split:
        expected = {c: reference[1][c] for c in rows}
        equal(partitions(p.sites), partitions(expected), "deadline call sites")
    if p.original:
        equal(pcs, {0x3A60AD, 0x3A7DE7, 0x3A8AA8}, "original return PCs")
    print(
        len(rows),
        "frames,",
        sum(len(r.calls) for r in rows.values()),
        "events, Instant::add returns",
        *[hex(pc) for pc in sorted(pcs)],
    )
    return rows, p.sites


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument(
        "--split-deadlines",
        action="store_true",
        help="Require the same grouping of screenshot, summary and clip deadline sites on --player builds",
    )
    for role in ("previous", "player"):
        parser.add_argument("--" + role, action="append", type=Path, default=[])
    if not __debug__:
        parser.error("run without -O")
    args = parser.parse_args()
    if args.split_deadlines and not args.player:
        parser.error("--split-deadlines requires --player")
    reference = run(None, args.trace)
    for role in ("previous", "player"):
        for path in getattr(args, role):
            run(
                path,
                args.trace,
                reference,
                role == "previous",
                role == "player" and args.split_deadlines,
            )


if __name__ == "__main__":
    main()

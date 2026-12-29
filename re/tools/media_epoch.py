#!/usr/bin/env python3
"""Compare the media file clock at Unix epoch against Linux 2.0.60.

Run the guest media prefix with synthetic Godot, panel, encoder and clock
boundaries. Change only the timestamp after mkdir. The guest computes
duration_since. Stop on the first Result::unwrap_failed, before unwinding.
"""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE

from media_feedback import Case, Flow
from player_machine import DI, SI, DX, IP, SP, R8
from screenshot_lifetime import MASK, equal


class Epoch(Flow):
    def __init__(self, path):
        super().__init__(path, False)
        m = self.m
        if self.original:
            clock = m.rq(0x9BA8C0)
            panic = m.rq(0x9BA678)
            equal((m.rq(0x9BA8C8), panic), (0x8FC430, 0x925430), "original slots")
        else:
            clock = m.one("<std::time::SystemTime>::now")
            panic = m.one("core::result::unwrap_failed")
        base = m.hooks[clock]

        def now(u):
            pick = self.calls and self.calls[-1][0][0] == "mkdir"
            result = base(u)
            if pick:
                self.nanos = self.file_times[self.reads]
                self.reads += 1
                sec, ns = divmod(self.nanos, 10**9)
                u.reg_write(DX, ns)
                return sec & MASK
            return result

        m.hooks[clock] = now
        m.uc.hook_add(UC_HOOK_CODE, self.unwrap, begin=panic, end=panic)
        m.uc.ctl_flush_tb()

    def unwrap(self, u, pc, *_):
        m = self.m
        msg = m.rd(u.reg_read(DI), u.reg_read(SI)).decode()
        equal(msg, "called `Result::unwrap()` on an `Err` value", "panic")
        self.location = u.reg_read(R8)
        addr, n, line, col = struct.unpack("<QQII", m.rd(self.location, 24))
        source = m.rd(addr, n).decode()
        assert source.endswith("src/graphwar_root_node.rs"), source
        sec, ns = struct.unpack("<QI", m.rd(u.reg_read(DX), 12))
        equal(sec * 10**9 + ns, -self.nanos, "SystemTimeError")
        self.trap = (hex(m.rq(u.reg_read(SP))), source, line, col)
        self.hit = True
        u.reg_write(IP, m.RET_SENTINEL)
        u.emu_stop()

    def check(self, mode, nanos, previous):
        self.trap, self.file_times, self.reads = None, (nanos,), 0
        row = self.run(Case(mode, mode))
        equal(self.reads, 1, "one file clock")
        names = [op[0] for op, *_ in row.calls]
        saves = [op[1] for op, *_ in row.calls if op[0] in ("png", "save")]
        trapped = nanos < 0 and not previous
        equal(self.trap is not None, trapped, (mode, nanos, previous, saves))
        if trapped:
            if self.original:
                ret, line, col = {
                    "image": ("0x3a9594", 934, 104),
                    "summary": ("0x3a952c", 1017, 104),
                    "clip": ("0x3a9164", 1091, 96),
                }[mode]
                equal(self.trap, (ret, "src/graphwar_root_node.rs", line, col), mode)
            equal(names[-2:], ["mkdir", "system"], "before save")
            equal(len(row.logs), 1, "directory log only")
            equal(saves, [], "no save")
            equal(names.count("drop"), 0, "before drop")
        else:
            ext = "png" if mode == "image" else "mp4"
            equal(len(saves), 1, "one save")
            assert saves[0].endswith(f"/graphwar_{max(0, nanos // 10**9)}.{ext}")
            equal(len(row.logs), 2, "directory and result")
        print(mode, nanos, self.trap or saves)
        return row

    def overlap(self, times, panel, previous, sites):
        self.trap, self.file_times, self.reads = None, times, 0
        row = self.run(Case("overlap", "clip", panel=panel, delay=0))
        png = previous or times[0] >= 0
        video = png and (previous or times[1] >= 0)
        equal(self.reads, 1 + int(png), "file clocks")
        actions = [op[0] for op, *_ in row.calls]
        counts = [actions.count(k) for k in ("png", "add", "save", "drop")]
        equal(counts, list(map(int, (png, png, video, video))), (times, panel))
        equal(bool(self.trap), not video, "first failed timestamp")
        if self.trap:
            equal(self.trap, sites["clip" if png else "image"], "overlap location")
        return row


MARKERS = {
    "image": "unwrap()",
    "summary": "Self::capture_video_frame(host, true);",
    "clip": "Self::capture_video_frame(host, false);",
}
TIMES = (
    0,
    1,
    999_999_999,
    1_000_000_000,
    (1 << 63) * 10**9 - 1,
    -1,
    -1_000_000_000,
    -1_000_000_001,
    -(1 << 63) * 10**9,
)


def locations(sites, source=None):
    # Even when the machine code shares an error block, source locations
    # distinguish all three calls. Do not require original line numbers.
    names = [trap[1:] for trap in sites.values()]
    assert len(set(names)) == len(sites), "merged clock locations"
    for mode, (ret, path, line, col) in sites.items():
        equal(path, "src/graphwar_root_node.rs", mode)
        assert line and col, (mode, line, col)
        if source:
            assert source[line - 1][col - 1 :].startswith(MARKERS[mode]), (
                mode,
                line,
                col,
            )


def run(path=None, previous=False, reference=None, source=None, negative=False):
    p = Epoch(path)
    rows, sites, addresses = {}, {}, {}
    modes = list(MARKERS) if p.video else ["image"]
    for mode in modes:
        for ns in TIMES:
            key = mode, ns
            row = rows[key] = p.check(mode, ns, previous)
            if reference:
                lookup = mode, max(0, ns) if previous else ns
                equal(row, reference[lookup], key)
            if p.trap:
                equal(p.trap, sites.setdefault(mode, p.trap), (key, "stable location"))
                addresses[mode] = p.location
    if not previous:
        equal(list(sites), modes, "failed modes")
        locations(sites, source)
    if p.video:
        for panel in (False, True):
            for times in ((-1, 10**9), (10**9, -1), (0, 10**9), (10**9, 0)):
                key = panel, times
                row = rows[key] = p.overlap(times, panel, previous, sites)
                if reference:
                    lookup = (
                        panel,
                        tuple(max(0, t) for t in times) if previous else times,
                    )
                    equal(row, reference[lookup], key)
    print("checked", len(rows), "previous", previous)
    if p.video and negative and not previous:
        # Corrupt only the location in guest RAM. The trap and time stay valid.
        p.m.wr(addresses["clip"] + 16, p.m.rd(addresses["summary"] + 16, 8))
        p.check("clip", -1, False)
        equal(p.trap[1:], sites["summary"][1:], "changed clip location")
        try:
            locations(dict(sites, clip=p.trap))
        except AssertionError as error:
            assert str(error) == "merged clock locations"
            print("rejected merged summary and clip locations")
        else:
            raise AssertionError("accepted merged summary and clip locations")
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", type=Path, action="append", default=[])
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument(
        "--source", type=Path, help="graphwar_root_node.rs matching --player"
    )
    ap.add_argument(
        "--negative",
        action="store_true",
        help="merge two locations in a guest video player",
    )
    args = ap.parse_args()
    if not __debug__:
        ap.error("requires assertions")
    ref = run()
    for path in args.previous:
        run(path, True, ref)
    source = (
        args.source.read_text(encoding="utf8").splitlines() if args.source else None
    )
    if args.source and not args.player:
        ap.error("--source requires --player")
    checked = False
    for path in args.player:
        rows = run(path, False, ref, source, args.negative)
        checked |= ("clip", -1) in rows
    if args.negative and not checked:
        ap.error("--negative requires a --player with video codecs")


if __name__ == "__main__":
    main()

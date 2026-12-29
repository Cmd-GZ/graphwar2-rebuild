"""Compare logger ownership during PNG and video path queries in Linux ELFs.

The virtual host observes only the logger's strong/weak counters and borrow word.
Expected calls come from actual capture on the Linux reference. The executable
and host remain offline. No image, movie or persistent game state is written.
"""
import argparse
from collections import Counter
import gc
from pathlib import Path
from unittest.mock import patch

from unicorn import UC_HOOK_MEM_WRITE

from linux_oracle import REF_DIR, SHA256, emu
from player_machine import IP, player_elf_machines
import media_frame_paths as media
from screenshot_lifetime import MASK, Probe, cases


class Ownership:
    def __init__(self, m, logger):
        self.m, self.logger = m, logger
        self.events = []
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=logger, end=logger + 23)
        m.uc.ctl_flush_tb()

    def start(self):
        self.events.clear()
        self.initial = self.m.rq(self.logger)
        assert self.initial > 0 and self.m.rq(self.logger + 8) == 1
        assert self.m.rq(self.logger + 16) == 0

    def write(self, u, op, addr, width, value, _):
        raw = self.m.rq(self.logger)
        loan = self.m.rq(self.logger + 16)
        assert width == 8 and addr - self.logger in (0, 16)
        self.events.append((u.reg_read(IP), addr - self.logger, raw, loan, value & MASK))

    def check(self, label, active, previous, *, original=False):
        sc = self.initial
        extra = int(not previous)
        path = [(16, sc + extra, 0, MASK), (16, sc + extra, MASK, 0)]
        if not previous:
            path = [(0, sc, 0, sc + 1), *path, (0, sc + 1, 0, sc)]
        expected = path + [(16, sc, 0, MASK), (16, sc, MASK, 0)] if active else []
        assert [item[1:] for item in self.events] == expected, (label, self.events)
        assert self.m.rq(self.logger) == sc and self.m.rq(self.logger + 16) == 0
        if not active:
            return ()
        sites = tuple(pc for pc, *_ in self.events)
        if original:
            assert sites[:4] == (sites[0], 0x3B01C8, 0x3B0255, 0x3B0548)
            assert {
                0x3A59BD: (0x3A5C9B, 0x3A5D23),
                0x3A6EAB: (0x3A783A, 0x3A78CD),
                0x3A7C12: (0x3A85E2, 0x3A8685),
            }[sites[0]] == sites[4:]
        return tuple(map(hex, sites))


class Reference(media.Video):
    owner_traces = []

    def frame(self, *args):
        obs = Ownership(self, self.logger)
        obs.start()
        result = super().frame(*args)
        self.owner_traces.append(obs)
        return result


def png(p, previous=False):
    probe = Probe(p)
    watch = Ownership(probe.m, probe.logger)
    counts, sites = Counter(), Counter()
    for label, options, actions in cases():
        probe.reset(**options)
        for op in actions:
            watch.start()
            result = probe.step(op)
            counts["steps"] += 1
            if not isinstance(op, tuple):
                continue
            saved = sum(call[0] == "png" for call, _ in result.calls)
            assert saved <= 1
            pos = watch.check(label, saved, previous, original=p is None)
            if saved:
                sites[pos] += 1
                counts["png"] += 1
    assert counts == {"steps": 122, "png": 22}, counts
    print("PNG", dict(counts), dict(sites))
    return probe.hi != probe.root


class Capture(media.FrameProbe):
    def step(self, *args):
        self.watch.start()
        return super().step(*args)


def movies(rows, p=None, previous=False):
    if p is not None:
        probe = Capture(p)
        watch = probe.watch = Ownership(probe.m, probe.logger)
    counts, sites = Counter(), Counter()
    for row, original in zip(rows, Reference.owner_traces, strict=True):
        if p is None:
            watch = original
        else:
            probe.replay(row)
        saved = [op for op, *_ in row["ops"] if op in ("save", "save_png")]
        assert len(saved) <= 1
        pos = watch.check(row["label"], saved, previous, original=p is None)
        if saved:
            sites[pos] += 1
            counts[saved[0]] += 1
        else:
            counts["no save"] += 1
    assert counts == {"save": 7, "save_png": 2, "no save": 10}, counts
    print("VIDEO", dict(counts), dict(sites))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", type=Path, action="append", default=[])
    ap.add_argument("--player", type=Path, action="append", default=[])
    args = ap.parse_args()
    if not __debug__:
        ap.error("requires assertions")
    if args.previous or args.player:
        assert set(player_elf_machines(args.previous, args.player).values()) == {62}
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux", SHA256)
    assert png(None)
    with patch.object(media, "Video", Reference):
        rows = media.cases()
    movies(rows)
    for p in args.previous + args.player:
        old = p in args.previous
        video = png(p, old)
        if video:
            movies(rows, p, old)
        gc.collect()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Compare screenshot fields, logger traffic and callback order in Linux players.

All media and OS calls have the same offline substitutes as screenshot_lifetime.
Ordinary players stop before the writer gates. --video includes both gates
with an empty writer, stopping on the first button receiver read. Report tag
width and an optional reload of the same Rc separately.
"""

import argparse
from collections import Counter, defaultdict
import gc
from pathlib import Path

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from player_machine import IP, player_elf_machines
from screenshot_access import FIELDS
from screenshot_lifetime import MASK, Probe, cases, compare, validate_reference


class Requests(Probe):
    def __init__(self, path, video=False):
        self.video = video
        super().__init__(path)
        if not self.original:
            assert (self.hi != self.root) == video, "wrong player role"
        self.fields = {self.hi + k: v for k, v in FIELDS.items()}
        if video:
            self.fields[self.root + 0xC8] = ("writer", 8)
            if self.original:
                rx = self.root + 0x90
                self.m.uc.hook_add(UC_HOOK_MEM_READ, self.stop, begin=rx, end=rx)
        self.fields[self.hi + 0x1B0] = ("logger", 8)
        for i, name in enumerate(("strong", "weak", "borrow")):
            self.fields[self.logger + i * 8] = (name, 8)
        for addr, size in ((self.root, 0x1800), (self.logger, 24)):
            self.m.uc.hook_add(
                UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
                self.sample,
                begin=addr,
                end=addr + size - 1,
            )
        self.m.uc.ctl_flush_tb()

    def stop(self, u, *args):
        if self.original and self.video:
            if u.reg_read(IP) == 0x3A619C:
                assert self.gate is None
                self.gate = len(self.seq)
                return
            assert u.reg_read(IP) == 0x3A6A16
            assert args[:3] == (UC_MEM_READ, self.root + 0x90, 4)
        super().stop(u, *args)

    def record(self, *call):
        self.seq.append(("@" + call[0], None, None))
        super().record(*call)

    def sample(self, u, access, p, width, value, _):
        if not any(p < a + n and a < p + width for a, (_, n) in self.fields.items()):
            return
        name, _ = self.fields[p]
        if access == UC_MEM_READ:
            value = int.from_bytes(self.m.rd(p, width), "little")
            name = "R" + name
        else:
            value &= (1 << (width * 8)) - 1
            name = "W" + name
        if name in ("Rns", "Wns") and width == 4 and value == self.ns_none:
            value = None
        if name == "Rwriter":
            assert width == 8 and value == (1 << 63 if self.original else MASK)
            value = None
        if name == "Rlogger":
            assert width == 8 and value == self.logger
            value = "logger"
        self.seq.append((name, width, value))
        self.sites[name][u.reg_read(IP)] += 1

    def run(self):
        self.sites = defaultdict(Counter)
        rows = {}
        for label, options, actions in cases():
            self.reset(**options)
            steps = []
            for i, op in enumerate(actions):
                self.seq, self.gate = [], None
                row = self.step(op)
                if self.original and self.video and isinstance(op, tuple):
                    pending = int(row.after.countdown is not None)
                    writer = ("Rwriter", 8, None)
                    tail = [("Rtag", 4, pending)] + [writer] * pending + [("Rsummary", 1, 0), writer]
                    assert self.gate is not None and self.seq[self.gate:] == tail
                steps.append(row)
                rows[label, i, op] = row, self.seq
            if self.original:
                validate_reference(label, options, steps)
        return rows


def differences(expected, observed, where, video=False):
    """Compare permission and logging events, reporting two read differences."""
    delta = Counter()
    tags = [i for i, (op, _, _) in enumerate(expected) if op == "Rtag"]
    frame = isinstance(where[2], tuple)
    assert len(tags) == int(frame) * (2 if video else 1)
    pattern = list(expected)
    if tags:
        i = tags[0]
        op, width, value = pattern[i]
        assert width == 1 and value in (0, 1)
        if observed[i] == (op, 4, value):
            pattern[i] = observed[i]
            delta["wider-tag"] += 1
    if ("@png", None, None) in pattern:
        i = pattern.index(("Wstrong", 8, 4)) + 1
        pointer = ("Rlogger", 8, "logger")
        assert pattern[i - 3 : i + 1] == [
            pointer,
            ("Rstrong", 8, 3),
            ("Wstrong", 8, 4),
            pointer,
        ]
        if observed[i] != pointer:
            del pattern[i]
            delta["fewer-reloads"] += 1
    assert pattern == observed, (where, pattern, observed)
    return delta


def sites(probe):
    for key in ("Rtag", "Wwait", "Rlogger", "Wstrong", "Rwriter"):
        if not probe.sites[key]:
            continue
        print(key, {hex(pc): n for pc, n in probe.sites[key].items()})


def negatives(reference, video):
    key = "ok", 2, (100, 1)
    _, seq = reference[key]
    tag = seq.index(("Rtag", 1, 1))
    reload = seq.index(("Wstrong", 8, 4)) + 1
    clear = seq.index(("Wtag", 4, 0))
    assert seq[reload] == ("Rlogger", 8, "logger")
    bad = [
        seq[:tag] + [("Rtag", 2, 1)] + seq[tag + 1:],
        seq[:reload] + [seq[reload + 1], seq[reload]] + seq[reload + 2:],
        seq[:clear] + seq[clear + 1:],
    ]
    if video:
        assert seq[-1] == ("Rwriter", 8, None)
        bad.extend([seq[:-1], seq[:-3] + [("Rtag", 1, 0)] + seq[-2:]])
    for altered in bad:
        try:
            differences(seq, altered, key, video)
        except AssertionError as e:
            assert e.args and e.args[0][0] == key
        else:
            raise AssertionError("undetected request mutation")
    print("rejected", len(bad), "request mutations")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", default=[], help="ordinary player")
    ap.add_argument("--video", type=Path, action="append", default=[], help="video-enabled player")
    ap.add_argument("--exact-reads", action="store_true")
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    if not __debug__ or set(player_elf_machines(args.player, args.video).values()) != {62}:
        ap.error("requires assertions and Linux x86-64 players")
    for video, group in ((False, args.player), (True, args.video)):
        if group:
            run(args, video, group)


def run(args, video, group):
    ref = Requests(None, video)
    reference = ref.run()
    assert ref.sites["Rlogger"][0x3A59B6] == ref.sites["Rlogger"][0x3A59C6] == 22
    count = sum(len(seq) for _, seq in reference.values())
    if video:
        assert ref.sites["Rtag"] == {0x3A5789: 88, 0x3A61AE: 88}
        assert ref.sites["Rwriter"] == {0x3A61C8: 31, 0x3A6608: 88}
        assert count == 1870
    else:
        assert ref.sites["Rtag"] == {0x3A5789: 88}
        assert count == 1575
    kinds = Counter("frame" if isinstance(op, tuple) else op for _, _, op in reference)
    assert kinds == {"yes": 21, "ask": 7, "grant": 4, "deny": 2, "frame": 88}
    print("reference", dict(kinds), "events", count)
    if args.negative:
        negatives(reference, video)
    sites(ref)
    for path in group:
        probe = Requests(path, video)
        results = probe.run()
        assert list(results) == list(reference)
        delta = Counter()
        for key, (row, seq) in results.items():
            expected, ops = reference[key]
            compare(row, expected, key)
            delta.update(differences(ops, seq, key, video))
        print(
            "events",
            sum(len(seq) for _, seq in results.values()),
            "read differences",
            dict(delta),
        )
        sites(probe)
        if args.exact_reads:
            assert not delta, delta
        del probe
        gc.collect()


if __name__ == "__main__":
    main()

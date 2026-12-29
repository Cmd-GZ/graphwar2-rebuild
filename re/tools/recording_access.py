"""Sample media control fields with and without stubbing add_video_frame.

Run under the supplied offline guest. Both use the same empty packed image,
format ordinal five and synthetic writer as media_frame_paths.py. No actual
encoder, viewport, network, filesystem writes or game UI are used.
"""

import argparse
from collections import Counter
from pathlib import Path
import struct
from unittest.mock import patch

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from player_machine import IP
import media_frame_paths as media
from screenshot_access import FIELDS

MARKERS = {
    0x3A648F: "add",
    0x3A68AD: "add",
    0x3A7748: "save",
    0x3A84FB: "save",
    0x3A7ADF: "drop",
    0x3A88AC: "drop",
    0x3A65D0: "next",
    0x3A6A06: "inject",
    0x3A60DD: "enable",
    0x3A7E12: "enable",
    0x3A8AD8: "enable",
    0x3A7EB7: "bus_mute",
}


class Watch:
    def __init__(self, m, r, absent):
        self.m, self.r, self.absent = m, r, absent
        self.fields = {r + 0x1500 + k: v for k, v in FIELDS.items()}
        self.fields[r + 0xC8] = ("writer", 8)
        self.clear()
        m.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.access, begin=r, end=r + 0x17FF
        )
        m.uc.ctl_flush_tb()

    def clear(self):
        self.seq = []
        self.all = []
        self.inactive = []
        self.samples = []

    def event(self, k):
        self.seq.append("@" + k)
        self.all.append("@" + k)
        self.samples.append(("@" + k, None, None))

    def access(self, uc, kind, p, n, value, data):
        if not any(p < x + s and x < p + n for x, (_, s) in self.fields.items()):
            return
        name = self.fields.get(p, (hex(p - self.r),))[0]
        read = kind == UC_MEM_READ
        token = f"{'R' if read else 'W'}{name}/{n}"
        if read:
            value = int.from_bytes(self.m.rd(p, n), "little")
            # Monitor overlap even for a single load spanning multiple fields.
            for tag, empty, start, width in (
                (0x15C8, 0, 0x15CC, 4),
                (0x15D8, self.absent, 0x15D0, 8),
            ):
                off = p - self.r
                if (
                    start < off + n
                    and off < start + width
                    and self.m.u32(self.r + tag) == empty
                ):
                    self.inactive.append((len(self.seq), off, n))
        else:
            value &= (1 << (8 * n)) - 1
            tag = (
                "none"
                if name == "ns" and n == 4 and value == self.absent
                else hex(value)
            )
            token += "=" + tag
        self.samples.append((token.split("=")[0], value, uc.reg_read(IP)))
        self.seq.append(token)
        self.all.append(token + "@" + hex(uc.reg_read(IP)) + "=" + hex(value))


class Original(media.Video):
    traces_out = []

    def frame(self, *a):
        w = Watch(self, self.me, 10**9)
        for addr in MARKERS:
            self.trace(addr, lambda u, pc: w.event(MARKERS[pc]))
        self.traces_out.append(w)
        return super().frame(*a)


class Built(media.FrameProbe):
    def __init__(self, p):
        super().__init__(p)
        self.w = Watch(self.m, self.root, self.ns_none)

    def record(self, *a):
        if a[0] in MARKERS.values():
            self.w.event(a[0])
        super().record(*a)

    def step(self, *a):
        self.w.clear()
        return super().step(*a)


class Narrow(Built):
    """Replace the image/encoding boundary, not add_video_frame itself."""

    def hook(self, pc, cb):
        m = self.m
        if cb != self.add:
            return super().hook(pc, cb)
        from campaign_dispatch import calls
        from player_machine import DI, SI, DX

        host = "VideoCaptureHost" if self.frame_fields is None else "RecordingFrame"
        assert pc == m.pick(f"::{host}>::add_video_frame")
        sites = {d for a, b, d in calls(m, pc)}

        def patch(name, fn):
            [addr] = {k for k, n in m.symbols if n.endswith(name) and k in sites}
            super(Narrow, self).hook(addr, fn)

        def image(u):
            assert m.rq(u.reg_read(SI)) == 3
            p = u.reg_read(DI)
            m.wr(p, bytes(16))
            self.array = p
            return p

        def empty(u):
            assert u.reg_read(DI) == self.array
            return 1

        def release(u):
            assert u.reg_read(DI) == self.array
            self.array = None
            return 0

        def fmt(u):
            assert m.rq(u.reg_read(DI)) == 3 and self.array is None
            return 5

        def add(u):
            assert u.reg_read(DI) == self.root + 0xC8
            assert struct.unpack("<QQQ", m.rd(u.reg_read(SI), 24)) == (0, 1, 0)
            assert u.reg_read(DX) == 5
            return self.note("add")

        patch("::Image>::get_data", image)
        patch("::PackedElement>::op_is_empty", empty)
        patch("::PackedElement>::ffi_destroy", release)
        patch("::Image>::get_format", fmt)
        patch("::GraphwarVideoWriter>::add_frame", add)


def canonical(w, reference, writer):
    """Preserve the gate reads: only valid per-build None and the PNG tag width vary."""
    assert not w.inactive
    tokens = [t for t, _, _ in w.samples]
    first, second = [i for i, t in enumerate(tokens) if t == "Rsummary/1"]
    ns = tokens.index("Rns/4")
    assert first == 0 and first < ns < second
    gates = [i for i in range(ns + 1, second) if tokens[i] == "Rtag/4"]
    assert len(gates) == 1, ("summary countdown before writer", tokens)
    gate = gates[0]
    expected = {gate + 1} if w.samples[gate][1] else set()
    if not w.samples[second][1]:
        expected.add(second + 1)
    actual = {i for i, t in enumerate(tokens) if t == "Rwriter/8"}
    assert actual == expected, (actual, expected, tokens)
    empty = 1 << 63 if reference or w.absent == 10**9 else 2**64 - 1
    live = bool(writer)
    result = []
    for i, (tag, val, pc) in enumerate(w.samples):
        if tag == "Rwriter/8":
            assert val == (0 if live else empty)
            if not live:
                val = None
        if tag == "Wwriter/8":
            assert tokens[i - 1] == "@drop" and val == empty
            val = None
            live = False
        if tag in ("@add", "@save", "@drop"):
            assert live
        if tag in ("Rns/4", "Wns/4"):
            assert val == w.absent or val < 10**9
            if val == w.absent:
                val = None
        if tag.startswith("Rtag"):
            assert val in (0, 1)
            if i < ns:
                assert tag in ("Rtag/1", "Rtag/4")
                tag = "Rtag/png"
            else:
                assert i == gate and tag == "Rtag/4"
        result.append((tag, val))
    return result


def previous(player, rows):
    """Reproduce the former writer rechecks at both callback depths."""
    broad, narrow = Built(player), Narrow(player)
    reads = Counter()
    for row in rows:
        assert broad.replay(row) == narrow.replay(row)
        # Stubbing the old host method itself hides its check for a writer.
        seq = narrow.w.samples
        for i, (op, _, _) in enumerate(seq):
            if op == "Rwriter/8":
                reads[seq[i + 1][0]] += 1
        stripped = [x for i, x in enumerate(seq) if not (
            x[0] == "Rwriter/8" and seq[i + 1][0] == "@add"
        )]
        assert broad.w.samples == stripped, row["label"]
    assert reads == {"Rtag/1": 19, "Rsummary/1": 7, "@add": 13, "@save": 7}
    print("previous writer reads", sum(reads.values()), "followed by", dict(reads))


def check(player, rows, trace=False):
    broad, narrow = Built(player), Narrow(player)
    calls, widths = Counter(), Counter()
    sites = [Counter(), Counter(), Counter()]
    rejected = Counter()
    for row, ref in zip(rows, Original.traces_out, strict=True):
        assert broad.replay(row) == narrow.replay(row)
        assert broad.w.samples == narrow.w.samples, row["label"]
        expected = canonical(ref, True, row["before"][2])
        for role, w, reads in zip(
            ("reference", "broad", "narrow"), (ref, broad.w, narrow.w), sites, strict=True
        ):
            assert canonical(w, role == "reference", row["before"][2]) == expected, row["label"]
            reads.update(hex(pc) for t, _, pc in w.samples if t == "Rwriter/8")
            if trace:
                print(row["label"], role, *w.all)
        calls.update(x for x in ref.seq if x.startswith("@"))
        for a, b in zip(ref.samples, narrow.w.samples, strict=True):
            if a[0] != b[0]:
                assert a[0] == "Rtag/1" and b[0] == "Rtag/4"
                widths[(a[0], b[0])] += 1
        # Reintroduce the old redundant reads into each observed trace.
        # These are observer controls, not extra runs of either ELF.
        for i, (key, _, pc) in enumerate(narrow.w.samples):
            if key not in ("@add", "@save"):
                continue
            narrow.w.samples.insert(i, ("Rwriter/8", 0, None))
            try:
                canonical(narrow.w, False, row["before"][2])
            except AssertionError:
                rejected[key] += 1
            else:
                raise AssertionError((row["label"], key, "extra writer check accepted"))
            finally:
                narrow.w.samples.pop(i)
    assert len(rows) == 19 and sum(calls.values()) == 44
    assert (calls["@add"], calls["@save"]) == (13, 7)
    assert rejected == {"@add": 13, "@save": 7}
    assert sites[0] == {"0x3a61c8": 12, "0x3a6608": 13}
    assert [sum(b.values()) for b in sites] == [25, 25, 25]
    print("PASS frames", len(rows), "callbacks", sum(calls.values()), dict(calls))
    for role, result in zip(("reference", "broad", "narrow"), sites, strict=True):
        print(role, "writer reads", sum(result.values()), dict(result))
    print("PNG tag width differences", dict(widths))
    print("Log-level recheck mutations rejected", dict(rejected))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions are required")
    Original.traces_out.clear()
    with patch.object(media, "Video", Original):
        rows = media.cases()
    for p in args.previous:
        previous(p, rows)
    for p in args.player:
        check(p, rows, args.trace)


if __name__ == "__main__":
    main()

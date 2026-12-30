"""Independent ARM64 room roster consumers. No edits to guest memory."""

import argparse
import contextlib
import gc
import io
import unittest
from pathlib import Path
from hashlib import sha256
from pending_boundaries import REF, ORIGINAL, SAMPLES, entries
from pending_manifest import check_products
from pending_server import (
    Host,
    MUT,
    PC,
    UC_MEM_WRITE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
)


class Readback(Host):
    def installed(self):
        super().installed()
        self.consumed = []
        self.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
            self.collect,
            begin=self.pending,
            end=self.pending + 23,
        )

    def collect(self, u, op, addr, width, value, _):
        # The state change itself frees and replaces the old header. Watch all other users.
        if self.stage is not None and "done" not in self.stage:
            return
        assert self.rq(self.g - 8) == MUT and self.rq(self.t - 8) == 0
        assert width == 8
        assert addr in (self.pending + 8, self.pending + 16)
        writing = op == UC_MEM_WRITE
        assert not writing or addr == self.pending + 16
        self.consumed.append(
            (
                len(self.stages),
                self.tick_count,
                self.callback,
                "W" if writing else "P" if addr == self.pending + 8 else "L",
                value if writing else self.rq(self.pending + 16),
                u.reg_read(PC),
            )
        )


def observations(h, rows):
    want = []
    n = len(h.first)
    if not h.timeout:
        for left in range(n, 0, -1):
            want.extend(
                (1, 8 - left, 0, op, v)
                for op, v in (
                    ("L", left),
                    ("P", left),
                    ("W", left - 1),
                    ("L", left - 1),
                )
            )
    want.append((1, h.sync, 0, "L", n if h.timeout else 0))
    if h.timeout:
        want.append((1, h.sync, 0, "P", n))
    want.append((1, h.sync, 0, "W", 0))
    for left in range(n, 0, -1):
        want.extend(
            (2, h.sync, 37, op, v)
            for op, v in (("L", left), ("P", left), ("W", left - 1))
        )
    assert [r[:-1] for r in rows] == want, ("untracked roster consumer", rows)
    owners = []
    for count, tick, tag, op, size, pc in rows:
        if op == "L":
            if tag == 37:
                assert pc == h.reader
            owners.append(pc)
    if h.reference:
        assert (
            owners
            == ([] if h.timeout else [0x3BC2EC, 0x4AB71C] * n)
            + [0x4A71C8]
            + [0x4ABB08] * n
        )
    return owners


def main(root, keys):
    check_products(root, SAMPLES)
    assert sha256(REF.read_bytes()).hexdigest() == ORIGINAL
    shared = {}
    for key in ("original", *keys):
        if key != "original":
            path = root / SAMPLES[key][0]
            entries(path, *SAMPLES[key][1:])
        else:
            path = None
        role = "A" if path is None else "B" if key.startswith("99") else "legacy-plain"
        for mode in ("simultaneous", "sequential", "timeout"):
            h = Readback(path, mode, role)
            with contextlib.redirect_stdout(io.StringIO()):
                res = h.play()
            assert shared.setdefault(mode, res) == res
            rows = h.consumed
            pcs = observations(h, rows)
            for altered in (rows[1:], rows[1:2] + rows[:1] + rows[2:], rows[:1] + rows):
                with unittest.TestCase().assertRaisesRegex(
                    AssertionError, "untracked roster consumer"
                ):
                    observations(h, altered)
            print(
                key,
                mode,
                len(rows),
                "first",
                rows[0][1],
                "len_reads",
                " ".join(f"{pc:x}" for pc in pcs),
                flush=True,
            )
            del h
            gc.collect()
    print("PASS", len(keys) + 1, "images × 3 modes × 3 independent trace controls")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--dir", required=True, type=Path)
    p.add_argument("--check", required=True, action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("assertions required")
    main(args.dir, SAMPLES)

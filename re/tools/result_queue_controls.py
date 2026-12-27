"""Reject invalid inlined FunctionManager appends in an emulated player room."""

import argparse
from collections import Counter
from pathlib import Path
import struct
from unittest.mock import patch

import result_lifetime_oracle as effects
from result_lifetime_oracle import HIGH, IP, Monitor, PlayerRoom, _require


def probe(path, fault=None):
    seen = Counter()

    class QueueCheck(Monitor):
        def qwrite(self, u, access, p, n, v, data):
            m = self.m
            if fault == "writer" and v == len(self.queue) + 1 and v == m.rq(p) + 1:
                u.reg_write(IP, m.qadd)
            super().qwrite(u, access, p, n, v, data)

        def queue_release(self, u, access, p, n, v, data):
            if self.pending_event is not None:
                _, _, tag, (cap, base, head, count) = self.pending_event
                seen[tag] += 1
                if tag == 36:
                    m = self.m
                    slot = base + 72 * ((head + count - 1) % cap)
                    if fault == "tag":
                        m.wr(slot, struct.pack("<Q", HIGH + 37))
                    elif fault == "tick":
                        m.wr(slot + 12, bytes(4))
                    elif fault == "length":
                        m.wr(m.queue + 48, bytes(8))
                    elif fault == "buffering":
                        m.wr(m.queue + 80, bytes([1]))
                    elif fault == "borrow":
                        m.wr(m.queue + 16, bytes(8))
                    elif fault == "release":
                        u.reg_write(IP, m.qadd)
            super().queue_release(u, access, p, n, v, data)

    m = PlayerRoom(path, 77)
    m.setup(False, False)
    with patch.object(effects, "Monitor", QueueCheck):
        actual = effects.play(m, "hits")
    _require(seen == {35: 2, 36: 2, 37: 2}, ("requires three inlined setters", seen))
    return actual


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, required=True, help="Unstripped x86-64 ELF with three inlined appends")
    args = p.parse_args()
    if not __debug__:
        p.error("Run without -O to keep all room checks")
    ref = effects.play(effects.Original(77, False, False), "hits")
    effects.compare(probe(args.player), ref)
    for field, reason in (
        ("tag", "inlined setter event"),
        ("tick", "active tick missing"),
        ("length", "changed queue"),
        ("buffering", "setter FIFO"),
        ("borrow", "event queue borrow"),
        ("release", "event borrow escaped"),
        ("writer", "unexpected inlined queue writer"),
    ):
        try:
            probe(args.player, field)
        except AssertionError as exc:
            _require(reason in str(exc), (field, reason, str(exc)))
            print("rejected", field, exc)
        else:
            raise AssertionError(("accepted", field))


if __name__ == "__main__":
    main()

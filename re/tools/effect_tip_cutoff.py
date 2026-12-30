#!/usr/bin/env python3
"""Follow controlled explosion tips from the Linux drawer to two Godot builds.

The input words are synthetic. The clock with pruning disabled is driven by
explicit tick callbacks, not a recording of a paused user interface.
"""

import argparse
from pathlib import Path
from struct import unpack
from tempfile import TemporaryDirectory

from effect_area import polygon
from effect_draw_oracle import Draw
import effect_scene as effects
from godot_pair import GAME, GODOT
from polygon_corners import model
from rematch_polygons import DISTRIBUTED, engine_indices


class Explosion(Draw):
    def __init__(self, x, speed_word):
        super().__init__()
        self.x = x
        self.speed_word = speed_word

    def next_word(self, uc):
        slot = self.draws
        value = super().next_word(uc)
        return (1 << 62, self.speed_word)[slot] if slot < 2 else value

    def receive(self, effect_id, start, kind):
        super().receive(effect_id, start, kind, center=(self.x, 12.0))


def track(x, speed_word, prune):
    m = Explosion(x, speed_word)
    m.run("ready")
    m.run("open")
    m.run("frame")
    m.run("effect", 19)
    m.run("frame")
    if prune:
        m.run("toggle")
        m.run("frame")
    assert (m.u32(m.tick + 40) == 10**9) == prune
    [entry] = m.buckets(m.scene + 48, 64)
    assert m.u32(entry) == 19 and m.rq(entry + 24) == 80
    p = m.rq(entry + 16)
    cx, cy, vx, vy, cut, duration, tag = unpack("<4d2IB", m.rd(p, 41))
    assert (cx, cy, cut, duration, tag) == (x, 12, 10, 15, 1)
    assert vx == speed_word * 2**-64 * 7.5 and 0 < vy < 1e-18
    tip = cx
    rows = []
    for t in range(27):
        if t:
            m.run("tick", 1)
            m.run("frame")
            # The cutoff tick takes just one substep. Test both f64 positions
            # even when narrowing their x coordinates gives the same f32.
            steps = 10 if t < 10 else int(t == 10)
            for _ in range(steps):
                tip += vx * (1 / 600)
        assert m.draws == 160 and m.u32(m.tick + 64) == t
        assert (0x444200 in m.visits) == prune
        present = not prune or t < 25
        assert m.rq(m.scene + 72) == int(present)
        primitives = m.draw()
        if present:
            assert m.rq(entry + 16) == p
            assert unpack("<dd", m.rd(p, 16)) == (tip, cy), (x, t, tip)
            if t in (9, 10):
                print(t, "tip x", hex(m.rq(p)))
        if not present or t > 25:
            assert [row[0] for row in primitives] == ["t"]
            continue
        assert len(primitives) == 81 and primitives[1][0] == "p"
        row = primitives[1][1:7]
        assert tuple(row) == polygon((tip, cy), (cx, cy))
        rows.append(row)
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.parse_args()
    if not __debug__:
        p.error("run without -O")
    batch = []
    for x, speed_word, rejected in [
        (14.0, 3 << 47, set(range(9, 25))),
        (14.0, 107 << 42, set(range(8, 25))),
        (16.0, 45 << 44, {5, 7}),
    ]:
        on = track(x, speed_word, True)
        off = track(x, speed_word, False)
        assert len(on) == 25 and len(off) == 26 and on == off[:25] and on[-1] == off[-1]
        assert {t for t, row in enumerate(on) if not model(row, False)[0]} == rejected
        print(
            x,
            speed_word,
            "retained tips",
            len(on),
            len(off),
            "rejected with pruning",
            sorted(rejected),
        )
        batch.extend(on + off)
    for x, power, k0, forward, reverse in [
        (14.0, -20, 26, "300000003", "333303333"),
        (16.0, -19, 14, "0303030", "3333333"),
    ]:
        for i, (a, b) in enumerate(zip(forward, reverse, strict=True)):
            row = list(polygon((x + (k0 + i) * 2**power, 12.0), (x, 12.0)))
            for v, size in [(row, a), (row[:2] + row[4:] + row[2:4], b)]:
                assert len(model(v, False)[0]) == int(size)
                batch.append(v)
    assert len(batch) == 185
    expected = [[model(row, shift)[0] for shift in (False, True)] for row in batch]
    assert all(len(pair[1]) == 3 for pair in expected)
    with TemporaryDirectory() as tmp:
        for path, digest, ver in [
            (GAME / "Graphwar.x86_64", DISTRIBUTED, "4.7"),
            (GODOT, effects.ENGINE, "4.7.2"),
        ]:
            result = engine_indices(
                path, digest, ver, Path(tmp) / ver, batch, ordered=True
            )
            for i, (have, want) in enumerate(zip(result, expected, strict=True)):
                assert have == want, (ver, i, have, want)
            print(
                ver,
                len(result),
                "pairs;",
                sum(not r[0] for r in result),
                "empty unshifted",
            )


if __name__ == "__main__":
    main()

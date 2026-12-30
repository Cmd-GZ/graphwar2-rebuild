#!/usr/bin/env python3
"""Compare all triangle indices from two pinned Godot versions, including retries.

The diagnostic only covers the listed binary32 triples. Permutations, origin
changes and adjacent bit patterns do not represent new observed submissions.
"""

from itertools import permutations
from pathlib import Path
from fractions import Fraction
import argparse
from collections import Counter
from struct import pack, unpack, iter_unpack
from tempfile import TemporaryDirectory

import effect_scene as fx
from godot_pair import GAME, GODOT
import rematch_polygons as rematch
from selftest_effect_sample import cases, WORDS


def f32(x):
    return unpack("<f", pack("<f", x))[0]


EPSILON = f32(1e-5)


def edge(a, b, c):
    # Round both edge vectors, both products and the difference separately.
    x, y = a
    return f32(f32(f32(b[0] - x) * f32(c[1] - y)) - f32(f32(b[1] - y) * f32(c[0] - x)))


def model(row, shift):
    vertices = list(iter_unpack("<ff", pack("<6I", *row)))
    if shift:
        px, py = vertices[0]
        vertices = [(f32(x - px), f32(y - py)) for x, y in vertices]
    area = fx.signed_area(row, shift)
    loop = (2, 0, 1) if area > 0 else (0, 2, 1)
    orders = [loop[i:] + loop[:i] for i in range(3)]
    cross = [edge(*(vertices[i] for i in indices)) for indices in orders]
    # Three vertices leave no inside-point test. More turns repeat the same corners.
    for phase, minimum in (("strict", EPSILON), ("relaxed", -EPSILON)):
        for k, value in enumerate(cross):
            if value >= minimum:
                return list(orders[k]), phase, k, area, cross
    return [], "rejected", None, area, cross


def inputs():
    rows, _ = cases()
    controls = []
    for adjust in (-1, 0, 1):
        # A control derived from tick 124, never submitted by the observed particle.
        copy = WORDS[124].copy()
        for i, delta in [(0, 6 + adjust), (1, 20), (3, -3)]:
            copy[i] += delta
        controls.append(copy)
    # Seven ticks, seven rematch triangles, and the independent level 7 case.
    original = rows[::2] + [rematch.ORIGINAL, *rematch.PLAYER, *fx.LEVEL_7.failures]
    original += controls
    original += [[0] * 6, list(unpack("<6I", pack("<6f", 0, 0, 1, 0, 0, 1)))]
    batch = []
    for row in original:
        for order in permutations(range(3)):
            batch.append([row[2 * i + j] for i in order for j in (0, 1)])
    return batch, controls


def exact_cross(row):
    points = map(Fraction, unpack("<6f", pack("<6I", *row)))
    x, y, a, b, c, d = points
    return (a - x) * (d - y) - (b - y) * (c - x)


def check_controls(controls):
    lower, middle, upper = [model(row, False) for row in controls]
    assert pack("<f", EPSILON) == pack("<I", 0x3727C5AC)
    assert all(r[3] == 0 for r in (lower, middle, upper))
    assert all(exact_cross(row) > 0 for row in controls)
    assert lower[0] == [] and upper[0] == [0, 2, 1]
    assert middle[:3] == ([2, 1, 0], "relaxed", 1)
    x, y, z = middle[4]
    assert x < -EPSILON <= y and z < -EPSILON
    assert all(len(model(row, True)[0]) == 3 for row in controls)
    for row, observation in zip(controls, (lower, middle, upper), strict=True):
        print(
            "control", row, "exact twice area", exact_cross(row), "model", observation
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    batch, controls = inputs()
    check_controls(controls)
    results = [[model(row, shift) for shift in (False, True)] for row in batch]
    expected = [[v[0] for v in pair] for pair in results]
    assert len(results) == 120
    counts = Counter((v[1], v[2]) for pair in results for v in pair)
    assert counts == {
        ("strict", 0): 162,
        ("strict", 1): 3,
        ("relaxed", 0): 37,
        ("relaxed", 1): 1,
        ("relaxed", 2): 1,
        ("rejected", None): 36,
    }
    print("model decisions", counts)
    for tick in (124, 125):
        row = WORDS[tick]
        assert exact_cross(row) > 0
        original = model(row, False)
        assert original[3] <= 0 and max(original[4]) < -EPSILON
        assert model(row, True)[1] == "strict"
        print(
            "observed input",
            tick,
            "exact twice area",
            exact_cross(row),
            "model",
            original,
        )
    with TemporaryDirectory() as tmp:
        for path, digest, version in [
            (GAME / "Graphwar.x86_64", rematch.DISTRIBUTED, "4.7"),
            (GODOT, fx.ENGINE, "4.7.2"),
        ]:
            observed = rematch.engine_indices(
                path, digest, version, Path(tmp) / version, batch, ordered=True
            )
            first_only = strict_only = different_order = 0
            for row, want, have, pair in zip(
                batch, expected, observed, results, strict=True
            ):
                assert want == have, (version, row, want, have, pair)
                for got, (_, _, _, area, cross) in zip(have, pair, strict=True):
                    # Compare two shortcuts against actual returned index triples.
                    first = [2, 0, 1] if area > 0 else [0, 2, 1]
                    shortcut = first if cross[0] >= -EPSILON else []
                    first_only += bool(got) != bool(shortcut)
                    different_order += got != shortcut
                    strict_only += bool(got) != (max(cross) >= EPSILON)
            print(
                version,
                len(observed),
                "pairs; wrong: first-only count/order",
                first_only,
                different_order,
                "strict-only count",
                strict_only,
            )
            assert (first_only, different_order, strict_only) == (2, 5, 39)


if __name__ == "__main__":
    main()

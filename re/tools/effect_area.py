#!/usr/bin/env python3
"""Check the captured level_7 tip, then bound one source of area cancellation.

The next step assumes free flight. The error bound is conditional on coordinate,
edge and vertex error limits. This is not a polygon validator or a diagnosis of
the first two unreproduced diagnostics.
"""

import argparse
from fractions import Fraction as Q
from math import sqrt
from struct import pack, unpack

from effect_scene import GROUP, LEVEL_7, TIP, signed_area

# Recorded f64 velocity of group 521, particle 57 in the synthetic replay.
VELOCITY = (0.0005662450832898556, 0.0071489023240474655)


def free_step(tip, velocity):
    x, y = tip
    dt = 1 / 600
    delta = 0.0
    for _ in range(10):
        assert delta < 1 / 60
        x += dt * velocity[0]
        y += dt * velocity[1]
        delta += dt
    assert delta >= 1 / 60
    return x, y


def polygon(tip, center=GROUP):
    x, y = tip
    a, b = center
    dx, dy = x - a, y - b
    distance = sqrt(dx * dx + dy * dy)
    if distance:
        dx, dy = dx / distance * 0.2, dy / distance * 0.2
    return unpack("<6I", pack("<6f", x, y, a - dy, b + dx, a + dy, b - dx))


def check_sample():
    # Only the first tick below was captured. Compare bits before taking areas.
    tip = free_step(GROUP, VELOCITY)
    assert pack("<dd", *tip) == pack("<dd", *TIP)
    words = polygon(tip)
    assert [list(words)] == LEVEL_7.failures
    assert signed_area(words, False) == 0
    assert signed_area(words, True) == 2.382288221269846e-5
    following = polygon(free_step(tip, VELOCITY))
    assert signed_area(following, False) == 6.103515625e-5
    assert signed_area(polygon(GROUP), False) == 0
    print(
        "recorded and free-flight areas",
        signed_area(words, False),
        signed_area(following, False),
    )


def error_bounds():
    # Three cross products on the narrowed coordinates. Each product has
    # magnitude < 512. Write each determinant as x*dy - y*dx to bound its
    # subtraction, even when its two rounded products are much larger.
    edge, e = Q(3, 5), Q(1, 100000)
    product, diff, add = Q(1, 2**16), Q(1, 2**20), Q(1, 2**18)
    determinant = (26 + 16) * (edge + 2 * e) + 2 * product
    assert 26 * 16 < 512 and determinant < 32
    assert 3 * (determinant + diff) + 2 * add < 128
    arithmetic = (6 * product + 3 * diff + 2 * add) / 2 + Q(1, 2**150)
    inputs = (edge + 2 * e) ** 2 - edge**2
    total = arithmetic + inputs
    assert 5 * total < Q(376, 10**6)

    # Lower bounds from the alternating series at the actual half-angle.
    # The sixth and seventh degree partial sums end in negative terms.
    r, outer = Q(3, 4), Q(5, 4)
    angle = Q.from_float(0.20943951023931953)
    assert 0 < angle < 1
    s = angle - angle**3 / 6 + angle**5 / 120 - angle**7 / 5040
    c = 1 - angle**2 / 2 + angle**4 / 24 - angle**6 / 720
    assert 2 * outer * angle < edge
    assert r * r + outer * outer - 2 * r * outer * c < edge * edge
    assert s > 0 and outer * c > r
    arrow = outer * s * (outer * c - r)
    assert arrow - total > Q(12277, 100000)
    print(
        "conditional bounds: arithmetic, input, arrow floor, 5x total",
        *map(float, (arithmetic, inputs, arrow - total, 5 * total)),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.parse_args()
    if not __debug__:
        cli.error("enable assertions")
    check_sample()
    error_bounds()

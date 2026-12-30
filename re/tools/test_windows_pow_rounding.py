"""Recorded x87 stages and negative controls for the power checker."""

import csv
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import unittest

import windows_pow_rounding as probe

DATA = Path(__file__).resolve().parents[1] / "fixtures/windows_pow_rounding.tsv"


def log_interval(x):
    """Bound ln(x) on [1, 2] with the odd series and a geometric tail."""
    if not 1 <= x <= 2:
        raise ValueError("logarithm outside reduced interval")
    r = (x - 1) / (x + 1)
    low = sum(2 * r**i / i for i in range(1, 70, 2))
    return low, low + 2 * r**71 / (71 * (1 - r * r))


LN2_LO, LN2_HI = log_interval(Fraction(2))
Q = 1 << 94


def log2_interval(x):
    e = x.numerator.bit_length() - x.denominator.bit_length()
    lo, hi = log_interval(x / (1 << e))
    return (
        e + Fraction(int(Q * lo / LN2_HI), Q),
        e + Fraction(int(Q * hi / LN2_LO) + 1, Q),
    )


def expm1_interval(x):
    """Bound 2**x - 1 on (0, 1). All terms are positive."""
    if not 0 < x < 1:
        raise ValueError("power outside reduced interval")

    def total(y):
        term, value = Fraction(1), Fraction(0)
        for n in range(1, 25):
            term *= y / n
            value += term
        # Every subsequent ratio is less than 1/2.
        return value, 2 * term * y / 25

    lo, _ = total(x * Fraction(int(LN2_LO * Q), Q))
    hi, tail = total(x * Fraction(int(LN2_HI * Q) + 1, Q))
    return lo, hi + tail


def trace(host, cpu=0, kind="00"):
    with DATA.open(encoding="ascii", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            if row.pop("host") == host:
                fields = " ".join(f"{k}={v}" for k, v in row.items() if v != "-")
                yield f"cpu={cpu} type={kind} {fields}"


class PowerTraceTests(unittest.TestCase):
    def test_ties_and_carry(self):
        for v, p, expected in [(9, 3, 8), (11, 3, 12), (15, 3, 16)]:
            self.assertEqual(probe.nearest(Fraction(v, 8), p), Fraction(expected, 8))
        with self.assertRaises(ValueError):
            probe.nearest(Fraction(1, 3), 53)
        for invalid in (
            "",
            "00000000000000000001",
            "7fff8000000000000000",
            "3fff0000000000000000",
            "ffff8000000000000000",
        ):
            with self.assertRaises(ValueError):
                probe.extended(invalid)

    def test_archived_stages(self):
        self.assertEqual(
            sha256(DATA.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
            "b1c8cd575af25b374c88b96bf4ff2088cd9b65c7b53c673819e792ca35ae80c8",
        )
        a = probe.native(trace("amd"))
        b = probe.native([*trace("intel", 0, "40"), *trace("intel", 8, "20")])
        low, high = probe.CWS
        self.assertEqual(
            {
                key: a[low][key] - b[low][key]
                for key in a[low]
                if a[low][key] != b[low][key]
            },
            {("p1", 0): 29, ("p2", 0): 39, ("p3", 0): 28},
        )
        self.assertEqual(a[high], b[high])
        for cpu in a, b:
            self.assertEqual(sum(cpu[low][k] != cpu[high][k] for k in cpu[low]), 13)
            for op in ("sqrt", "exp2"):
                self.assertEqual(cpu[low][op, 0], 0x3FF0000000000001)
                self.assertEqual(cpu[high][op, 0], 0x3FF0000000000002)

    def test_transcendentals_and_final_rounding(self):
        # Bound the exact result independently of the four rounded x87 stages.
        # The two middle deltas below are (AMD, Intel), in binary64 ulps.
        middle = {"p1": (15, -14), "p2": (19, -20), "p3": (14, -14)}
        left = {"p1": 3, "p2": -6, "p3": 1}
        with DATA.open(encoding="ascii", newline="") as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        self.assertEqual(len(rows), 60)
        for row in rows:
            x = Fraction(probe.number(int(row["x"], 16)))
            y = Fraction(probe.number(int(row["y"], 16)))
            case = row["case"]
            if case == "sqrt":
                # The 53-bit root is checked against squared midpoints in verify().
                continue
            a, b = log2_interval(x)
            u, v = expm1_interval(probe.extended(row["fraction"]))
            for field, lo, hi, limit in (
                ("log2", a, b, Fraction(593, 1000)),
                ("expm1", u, v, Fraction(625, 1000)),
            ):
                actual = probe.extended(row[field])
                ulp = Fraction(2) ** (int(row[field][:4], 16) - 16383 - 63)
                self.assertLess(max(abs(actual - lo), abs(actual - hi)), limit * ulp)

            # Both ends of the rigorous interval select the same significand.
            e = int(y * a)
            self.assertEqual(e, int(y * b))
            lo = 1 + expm1_interval(y * a - e)[0]
            hi = 1 + expm1_interval(y * b - e)[1]
            significand = round(lo * (1 << 52))
            self.assertEqual(significand, round(hi * (1 << 52)))
            bits = ((e + 1022) << 52) + significand
            move = int(row["step"])
            if case == "exp2":
                delta = int(row["cw"] == "037f")
            elif row["cw"] == "037f":
                delta = 0
            elif move == 0:
                delta = middle[case][int(row["host"] == "intel")]
            else:
                delta = -move * left[case]
            self.assertEqual(int(row["f64"], 16) - bits, delta, row)

    def test_missing_or_mixed_samples(self):
        rows = list(trace("amd"))
        for bad in (
            [],
            rows[:15],
            rows[1:],
            rows + rows,
            rows + [*trace("intel", 1)],
            rows + [rows[0].replace("cpu=0", "cpu=1")],
            [rows[0].replace("type=00", "type=20"), *rows[1:]],
            [rows[0] + " step=-1", *rows[1:]],
            [rows[0].replace("027f", "037f"), *rows[1:]],
        ):
            with self.assertRaises(ValueError):
                probe.native(bad)

    def test_bad_intermediate_even_if_final_bits_survive(self):
        for field in (
            "root",
            "x",
            "y",
            "log2",
            "product",
            "fraction",
            "expm1",
            "scaled",
            "f64",
        ):
            rows = list(trace("amd"))
            pos = next(i for i, s in enumerate(rows) if f" {field}=" in s)
            a, b = rows[pos].split(f" {field}=")
            value, *rest = b.split()
            # Modify a significant bit, not a low bit lost on the next store.
            bad = f"{int(value, 16) ^ (1 << 45):0{len(value)}x}"
            rows[pos] = a + f" {field}=" + " ".join([bad, *rest])
            with self.subTest(field=field), self.assertRaises(ValueError):
                probe.native(rows)


if __name__ == "__main__":
    unittest.main()

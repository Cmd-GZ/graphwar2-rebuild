"""Check the archived choices, source markers and relocation policy."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import team_balance_history as balance
import team_balance_layout as layout
import team_resend_history as resend


def records():
    lines = balance.TABLE.read_text("ascii").splitlines()
    if lines[0].split("\t") != balance.HEADER:
        raise ValueError("team balance header")
    for line in lines[1:]:
        fields = line.split("\t")
        yield (*fields[:-3], int(fields[-3]), int(fields[-2]), fields[-1])


class TeamBalanceTests(unittest.TestCase):
    def test_population_and_callees(self):
        rows = list(records())
        balance.validate(rows)
        self.assertEqual(sum(row[-3] for row in rows), 5904)
        self.assertEqual(sum(row[-2] for row in rows), 64944)
        self.assertEqual(sum(int(row[4], 16) != 0 for row in rows), 38)
        self.assertEqual(
            {row[:2] for row in rows if row[4] == "0x0"},
            {("a60", "arm64"), ("w53a", "x86_64"), ("m56", "arm64")},
        )

    def test_no_missing_or_duplicate_architecture(self):
        rows = list(records())
        for changed in (rows[:-1], rows[1:] + [rows[-1]]):
            with self.assertRaises(ValueError):
                balance.validate(changed)

    def test_wrong_call_or_read_site(self):
        rows = list(records())
        other = next(x for x in rows if x[0] == "l60")
        self.assertEqual(other[2:5], ("0x4739c0", "0x473ae0", "0x3c1b40"))
        for i, v in [
            (3, other[3]),
            (5, rows[0][6]),
            (7, rows[0][6]),
            (10, "0x0"),
            (11, 143),
            (12, 1583),
            (13, "f" * 64),
        ]:
            copy = list(rows[0])
            copy[i] = v
            with self.subTest(index=i), self.assertRaises(ValueError):
                balance.validate([tuple(copy), *rows[1:]])

    def test_queue_borrow_precedes_payload(self):
        self.assertEqual(resend.sequence(), ("check", "+Q", "key", "team", "-Q"))
        for reverse in (False, True):
            early = resend.sequence(True, reverse)
            self.assertEqual(sorted(early), sorted(resend.sequence()))
            self.assertNotEqual(early, resend.sequence())
            self.assertGreater(early.index("+Q"), early.index("key"))
            self.assertGreater(early.index("+Q"), early.index("team"))

    def test_control_groups(self):
        self.assertEqual(balance.expected_reads([], False), [])
        self.assertEqual(balance.expected_reads([6], True), [(0, 8)])
        self.assertEqual(balance.expected_reads([6], False), [(0, 8), (8, 8)])
        self.assertEqual(
            balance.expected_reads([1, 19], True), [(0, 8), (8, 8), (16, 8)]
        )
        self.assertEqual(
            balance.expected_reads([1, 19], False), [(0, 8), (8, 8), (16, 8), (24, 8)]
        )

    def test_projection_keeps_local_branches_and_comparisons(self):
        class Code:
            tag = "synthetic"
            arm = False

            def __init__(self, raw):
                self.vm = self
                self.raw = raw

            def mem_read(self, address, n):
                if address != 0x1000 or n != len(self.raw):
                    raise AssertionError((address, n))
                return self.raw

        def mask(text):
            raw = bytes.fromhex(text)
            return layout.normalize(Code(raw), 0x1000, len(raw))

        body, holes = mask("488b0500100000 e811220000 7503 0f9fc0 c3")
        self.assertEqual(holes, [3, 8])
        self.assertEqual(
            mask("488b0500200000 e833440000 7503 0f9fc0 c3"), (body, holes)
        )
        self.assertNotEqual(mask("488b0500100000 e811220000 7503 0f97c0 c3")[0], body)
        self.assertNotEqual(mask("488b0500100000 e811220000 7403 0f9fc0 c3")[0], body)
        with self.assertRaises(ValueError):
            mask("e800000000 c3")


if __name__ == "__main__":
    unittest.main()

"""Check that the room admission experiment distinguishes its controls."""

from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from admission_history import FAILS, TEXT, TOTALS, cases, expected_trace, locations
from admission_player import expected, products, verify_code
from admission_room import expected as expected_registry
from method_boundaries import overlapping_lines
from state_emit_locations import ROOT, SOURCE, source_sites


def android(**kw):
    return expected_trace(early=False, mac=False, arm=True, **kw)


class TestAdmission(TestCase):
    def test_inputs_are_distinct(self):
        rows = list(cases())
        self.assertEqual(Counter(k for k, _ in rows), TOTALS)
        self.assertEqual(len(rows), len({tuple(sorted(kw.items())) for _, kw in rows}))
        self.assertEqual({kw["stop"] for key, kw in rows if key == "fail"}, set(FAILS))
        self.assertIn("free", android(old=b"", spare=True, new=b""))
        self.assertNotIn("free", android(old=b"", new=b""))

    def test_original_sites(self):
        self.assertEqual(locations(True)[0], (1040, 18))
        self.assertEqual(locations(False)[0], (1048, 18))
        self.assertEqual(locations(False)[2:5], [(1033, 47), (74, 39), (1033, 47)])
        self.assertEqual(expected("candidate")[-2:], [(406, 26)] * 2)
        self.assertEqual(
            [c for _, c in expected("candidate")], [c for _, c in locations(False)]
        )
        self.assertNotEqual(expected("release"), expected("candidate"))
        self.assertNotEqual(expected("preclone"), expected("candidate"))
        self.assertRaises(ValueError, expected, "unknown")

    def test_rejection_precedes_capacity(self):
        self.assertEqual(
            android(count=10), "phase id lock get count +P -P dropP".split()
        )
        self.assertEqual(
            android(count=10, lock=True), "phase id lock queue +Q send6 main -Q".split()
        )
        self.assertEqual(
            android(phase=4, count=10, lock=True),
            "phase id queue +Q send6 main -Q".split(),
        )

    def test_capture_points(self):
        normal = android()
        self.assertLess(normal.index("id"), normal.index("get"))
        self.assertLess(normal.index("length"), normal.index("dropP"))
        late = android(mode="ref")
        self.assertGreater(late.index("id"), late.index("send29"))
        release = android(mode="release")
        self.assertLess(release.index("dropP"), release.index("send30"))
        self.assertEqual(android(stop="setter", new=TEXT), ["free", "fail"])
        self.assertEqual(
            android(stop="setter", new=TEXT, mode="preclone"),
            "free clone alloc copy fail".split(),
        )

    def test_extra_read_is_not_just_a_release_split(self):
        for mac, early, n in [
            (True, False, 2),
            (False, False, 1),
            (False, True, 2),
            (True, True, 2),
        ]:
            t = expected_trace(early=early, mac=mac, arm=False)
            self.assertEqual((t.count("queue"), t.count("phase")), (n, n))

    def test_overlap_and_branches(self):
        for x in [0x4780C0, 0x470EB0, 0x472470, 0x470840]:
            self.assertEqual(overlapping_lines(0x477140, x), {256})
            self.assertFalse(overlapping_lines(x, 0x477140))
        self.assertFalse(overlapping_lines(0x477140, 0x474A10))
        self.assertFalse(overlapping_lines(0x477540, 0x474A10))
        s = (ROOT / SOURCE).read_text()
        sites = source_sites(ROOT / SOURCE, False)
        self.assertEqual([v for v in sites.values() if v in (1040, 1044)], [1040, 1044])
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / SOURCE.name
            p.write_text(s.replace("if !self.lock {", "if self.lock {"))
            with self.assertRaises(AssertionError):
                source_sites(p, False)

    def test_registry_keeps_other_subscribers(self):
        rows = expected_registry()
        self.assertEqual(sum(len(r[1]) for r in rows), 106)
        self.assertEqual([e[0] for e, _ in rows[7][1]], [13] * 10 + [47, 45, 46, 48])
        self.assertEqual(rows[2][2], (301, 301))
        self.assertEqual(rows[-1][2], (302,))
        self.assertEqual(rows[2][1][10][1], (301,))
        self.assertEqual(rows[2][1][11][1], (301, 301))

    def test_require_controls_and_complete_instructions(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("baseline", "candidate"):
                (root / (name + ".so")).touch()
            self.assertEqual(len(products("arm99", root)), 2)
            self.assertRaises(ValueError, products, "arm96", root)
        self.assertRaises(
            ValueError,
            verify_code,
            {"join": ([0] * 188, [0] * 20), "set": ([0] * 49, [0] * 5)},
            "candidate",
        )

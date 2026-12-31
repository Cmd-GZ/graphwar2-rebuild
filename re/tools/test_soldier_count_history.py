"""Controls for requests with identical visible soldiers and different lifetimes."""

from types import SimpleNamespace
from unittest import TestCase
from soldier_count_history import OWNER, START, U32, expected, trials


class TestSoldierCount(TestCase):
    def test_decrements_do_not_advance_to_another_bucket(self):
        sample = SimpleNamespace(roster={11: OWNER, 23: OWNER, 5: OWNER, 91: 0})
        trace, before, events, seen, effects = expected(sample, "original", 3, 0)
        self.assertEqual(before, [(2, 0), (2, 1), (2, 2)])
        self.assertEqual(events, [(14, b"\x05\0\0\0")] * 3)
        self.assertEqual(seen, [5] * 3)
        self.assertFalse(effects)
        self.assertLess(trace.index("<Q"), trace.index("free", trace.index("dec")))
        sample.roster = {5: OWNER, 23: OWNER, 11: OWNER, 91: 0}
        self.assertEqual(expected(sample, "original", 3, 0)[3], [11] * 3)

    def test_ceiling_does_not_clip_helper_attempts(self):
        sample = SimpleNamespace(start=START)
        ref = expected(sample, "original", 0, 7)
        clipped = expected(sample, "cap", 0, 7)
        self.assertEqual(ref[2:], clipped[2:])
        self.assertEqual(ref[0].count("inc"), 7)
        self.assertEqual(clipped[0].count("inc"), 5)
        self.assertEqual(ref[1][-2:], [(2, 10), (2, 10)])
        self.assertEqual(list(ref[4]), [START, START + 1, U32, 0, 1])
        self.assertEqual([tag for tag, _ in ref[2]], [15, 56] * 5)

    def test_temporary_module_is_live_at_nested_calls(self):
        sample = SimpleNamespace(start=1)
        ref = expected(sample, "original", 0, 1)
        early = expected(sample, "short", 0, 1)
        self.assertEqual(ref[2:], early[2:])
        self.assertEqual(ref[1], [(2, 0)])
        self.assertEqual(early[1], [(1, 0)])
        self.assertEqual(ref[0][-2:], ["dropS2", "dropS1"])
        self.assertLess(early[0].index("dropS1"), early[0].index("inc"))

    def test_prefix_cannot_count_as_a_return(self):
        [kw] = [kw for kw in trials() if kw.get("limit")]
        trace, before, *payloads = expected(None, "original", **kw)
        self.assertEqual(trace[-1], "stop")
        self.assertNotIn("dropS1", trace)
        self.assertEqual(before, [(2, 0)] * 8)
        self.assertFalse(any(payloads))
        for phase in [0, 2, 3, 4, 5, 6, 7]:
            self.assertEqual(
                expected(None, "original", 0, U32, phase=phase)[0], ["phase"]
            )

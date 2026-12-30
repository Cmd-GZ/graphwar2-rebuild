"""Local replay history controls that do not need any original image."""

from collections import Counter
import struct
import unittest

import replay_checkpoint_history as history


class ReplayHistory(unittest.TestCase):
    def test_lookup_models_separate_only_on_injected_repeats(self):
        coverage = Counter()
        for values, probes, repeated in history.boundaries():
            self.assertEqual(repeated, len(values) != len(set(values)))
            for tick in probes:
                coverage[repeated] += 1
                right = next((v for v in values if v > tick), None)
                old = history.first_equal(values, tick)
                if repeated:
                    coverage["different"] += right != old
                else:
                    self.assertEqual(old, right)
        self.assertEqual(coverage, {False: 640, True: 304, "different": 58})
        self.assertEqual(history.first_equal([0, 0, 0], 0), 0)
        self.assertIsNone(history.first_equal([0, 0], 0))

    def test_methods_need_qualified_owner_and_unique_entry(self):
        base = "12graphwarrust22graphwar_replay_player"
        suffix = "20GraphwarReplayPlayer24get_next_clip_checkpoint"
        legacy = "_ZN" + base + suffix + "17h0123456789abcdefE"
        modern = "_RNvMNtCsabc_" + base + "NtB2_" + suffix
        for symbol in (legacy, modern):
            self.assertEqual(history.role(symbol), "player")
            self.assertIsNone(history.role(symbol + "closure"))
            self.assertIsNone(history.role(symbol.replace("GraphwarReplayPlayer", "GraphwarReplayWriter")))
        with self.assertRaises(ValueError):
            history.sites([(1, legacy), (2, modern)], {"player"})
        with self.assertRaises(ValueError):
            history.sites([(1, legacy)], {"backend"})

    def test_direct_root_call_observes_actual_owner(self):
        # Synthetic x86 call and AArch64 bl, both to 0x1100.
        points = dict(root=0x1000, player=0x1100)
        for code, arm in ((b"\xe8" + struct.pack("<i", 0xFB), False),
                          (struct.pack("<I", 0x94000040), True)):
            self.assertEqual(history.inspect_root(points, code, arm), 0x1000)
            with self.assertRaises(ValueError):
                history.inspect_root({**points, "backend": 0x1200}, code, arm)
            with self.assertRaises(ValueError):
                history.inspect_root(points, b"", arm)

    def test_growth_requires_five_matching_calls_and_return(self):
        calls = b"".join(b"\xe8" + struct.pack("<i", 0x100 - i * 5) for i in range(1, 6))
        self.assertEqual(history.growth_target(calls + b"\xc3", 0x1000, False), 0x1100)
        for bad in (calls, calls[:-5] + b"\xc3", calls + b"\xe8\x00\x00\x00\x00"):
            with self.assertRaises(ValueError):
                history.growth_target(bad, 0x1000, False)


if __name__ == "__main__":
    unittest.main()

"""Mutation controls for the interruption evidence, independent of guest execution."""

import gzip
import unittest

from replay_stop_boundary import projections, unpack, verify_cut


class RecordingBoundaryTests(unittest.TestCase):
    def test_single_complete_member(self):
        line = b'{"tick":8}\n'
        data = gzip.compress(line)
        self.assertEqual(unpack(data), line)
        for extra in (data[:-1], data + data, data + b"\0", gzip.compress(line[:-1])):
            with self.subTest(size=len(extra)), self.assertRaises(AssertionError):
                unpack(extra)

    def test_before_local_and_late_death(self):
        queued = ({93: 1, 95: 1}, {}, {144: [95]})
        local = ({93: 1, 95: 0}, {95: 144}, {})
        remote = ({93: 1, 95: 0}, {95: 146}, {})
        for tick, expected in [
            (7, (queued[0], {}, {})),
            (8, queued),
            (143, queued),
            (144, local),
            (145, local),
            (146, remote),
        ]:
            verify_cut(False, tick, expected, {})
            for changed in (queued, local, remote):
                if changed != expected:
                    with (
                        self.subTest(tick=tick, state=changed),
                        self.assertRaises(AssertionError),
                    ):
                        verify_cut(False, tick, changed, {})

    def test_pending_hole_requires_exact_circle(self):
        live = ({92: 1, 93: 1, 95: 1, 96: 1}, {}, {})
        circle = bytes.fromhex("e54938bb8a81eebfba490c022b872a40000000000000e03f")
        waiting = {83: [circle]}
        verify_cut(True, 82, live, waiting)
        verify_cut(True, 83, live, {})
        for tick, bad in (
            (82, {}),
            (82, {83: [circle[:-1] + b"\0"]}),
            (82, {84: [circle]}),
            (83, waiting),
        ):
            with self.subTest(tick=tick, state=bad), self.assertRaises(AssertionError):
                verify_cut(True, tick, live, bad)

    def test_eof_adds_one_tick(self):
        for due in (83, 144):
            rows = projections(due)
            at = [(sent + 2 + eof, key) for sent, key, eof in rows]
            self.assertEqual(
                at,
                [
                    (7, 77),
                    (8, 77),
                    (due - 1, 77),
                    (due, 77),
                    (due + 2, 77),
                    (9, 77),
                    (due, 77),
                    (due, 2),
                ],
            )
            self.assertEqual(len(set(rows)), len(rows))


if __name__ == "__main__":
    unittest.main()

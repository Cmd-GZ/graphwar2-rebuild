"""Counterexamples for the writer trace and decoded stream comparison."""

import unittest

from replay_export_scene import check_writes


def sample(size):
    # Use explicit independent counts for this control: one non-output encode
    # per file. The fourth encoder type is OpenH264's videoFrameTypeSkip.
    rows = [["button"]]
    for length, repetitions, step in ((4, 1, 16), (3, 30, 500)):
        count = stamp = index = 0
        for _ in range(length):
            block = [[count, stamp]]
            kinds = []
            for _ in range(repetitions):
                kinds.append(4 if index == 1 else 3)
                if index != 1:
                    count += 42
                index += 1
                stamp += step
                block.append([count, stamp])
            rows.append(dict(writes=block, types=kinds))
    media = [("h264", *size, 3), ("h264", *size, 89), ("png", *size, 1)]
    return rows, media


class WriterChecks(unittest.TestCase):
    size = (960, 640)

    def test_skip_advances_timestamp_without_output(self):
        rows, media = sample(self.size)
        self.assertEqual(check_writes(rows, media, self.size), [["button"]])

    def test_decoded_counts_alone_are_insufficient(self):
        for problem in ("missing", "kind", "time", "stream", "reset", "summary"):
            rows, media = sample(self.size)
            if problem == "missing":
                rows.pop(2)
            elif problem == "kind":
                rows[2]["types"][0] = 3
            elif problem == "time":
                rows[2]["writes"][1][1] = 16
            elif problem == "stream":
                rows[2]["writes"][1][0] += 1
            elif problem == "reset":
                rows[5]["writes"][0][1] = 64
            elif problem == "summary":
                rows[6]["types"].pop()
            with self.subTest(problem=problem), self.assertRaises(ValueError):
                check_writes(rows, media, self.size)

    def test_wrong_container_or_dimensions(self):
        for item in (("h264", 960, 640, 4), ("h264", 640, 480, 3), ("vp9", 960, 640, 3)):
            rows, media = sample(self.size)
            media[0] = item
            with self.subTest(item=item), self.assertRaises(ValueError):
                check_writes(rows, media, self.size)


if __name__ == "__main__":
    unittest.main()

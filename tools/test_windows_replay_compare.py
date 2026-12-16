"""The two runtime streams must line up before any difference is meaningful."""
from io import BytesIO
import json
import struct
import unittest
import zlib

from windows_replay_compare import compare


def trace(index, points, sid=9, cw="027f"):
    return f"18 {index} {sid} {cw} {len(points)//16}\n".encode() + points


def check(a, b, *controls):
    paths = [[0, 1, 2, i, len(p)//16, zlib.crc32(p), None]
             for i, p in enumerate(controls, start=3)]
    return compare(BytesIO(a), BytesIO(b), [json.dumps(dict(replay="18", paths=paths))])


class Compare(unittest.TestCase):
    def test_two_equal_crc_counts_can_mask_distinct_paths(self):
        a, b = bytes(16), struct.pack("<QQ", 1 << 63, 0x7ff8000000000001)
        left = trace(3, a) + trace(4, b)
        right = trace(3, b, cw="037f") + trace(4, a, cw="037f")
        result = check(left, right, a, a)
        self.assertEqual(result["control"], ("027f", "037f"))
        self.assertEqual((result["left_vs_linux"], result["right_vs_linux"]), (1, 1))
        self.assertEqual((result["changed_paths"], result["x"], result["y"]), (2, 2, 2))
        self.assertEqual((result["left_only"], result["right_only"]), (1, 1))

    def test_length_is_distinct_from_overlap(self):
        p = bytes(16)
        result = check(trace(3, p), trace(3, p + p), p)
        self.assertEqual((result["changed_length"], result["changed_paths"]), (1, 1))
        self.assertEqual(result.get("x", 0) + result.get("y", 0), 0)

    def test_strict_shape_and_identity(self):
        p = bytes(16)
        a = trace(3, p)
        for b in [a[:-1], a + b"x", trace(4, p), trace(3, p, sid=8), trace(3, p, cw="0000")]:
            with self.subTest(b=b), self.assertRaises(ValueError):
                check(a, b, p)
        with self.assertRaises(ValueError):
            check(a + trace(4, p, cw="037f"), a + trace(4, p), p, p)


if __name__ == "__main__":
    unittest.main()

"""Fail-closed checks for the low FDE probe runner. No external samples."""

import unittest

from low_fde_groups import check_output, require_keys


class ProbeTests(unittest.TestCase):
    def test_same_cardinality_is_not_membership(self):
        expected = {1, 2, 3}
        require_keys("demo", [3, 1, 2], expected)
        for rows in ([1, 2], [1, 2, 2], [1, 2, 4], [1, 2, 3, 3]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                require_keys("demo", rows, expected)

    def test_missing_duplicate_wrong_group_and_skips(self):
        receipt = b"subjects example 3\n"
        check_output("example", 3, receipt + b"observed")
        check_output("index", None, b"observed")
        for data in (
            b"",
            b"logs only",
            receipt,
            receipt * 2 + b"observed",
            b"subjects example 30\nobserved",
            b"subjects other 3\nobserved",
            receipt + b"SKIP missing evidence",
            receipt + b"observed\n  not run",
        ):
            with self.subTest(output=data), self.assertRaises(ValueError):
                check_output("example", 3, data)


if __name__ == "__main__":
    unittest.main()

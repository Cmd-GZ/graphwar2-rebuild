"""Guard the contact-set write without requiring a particular inlining decision."""

import unittest
from unittest.mock import patch

import hashmap_server_tail as tail


class ContactSiteTests(unittest.TestCase):
    def test_inlined(self):
        owner = tail.CALLS["solve"][0]
        with patch.object(tail, "inline_seen", return_value=400) as writer:
            tail.check_seen(None, 100, owner, 100, 400)
            writer.assert_called_once_with(None, 100)
            for fn, entry, pc in (
                (owner, 100, 399),
                (owner, 100, 401),
                (owner, 101, 400),
                (owner + "_other", 100, 400),
            ):
                with self.subTest(fn=fn, entry=entry, pc=pc), self.assertRaises(AssertionError):
                    tail.check_seen(None, 100, fn, entry, pc)

    def test_out_of_line(self):
        owner = "GraphwarShotCalculator::remove_duplicate_hits"
        with patch.object(tail, "inline_seen") as writer:
            tail.check_seen(None, 100, owner, 500, 520)
            writer.assert_not_called()


if __name__ == "__main__":
    unittest.main()

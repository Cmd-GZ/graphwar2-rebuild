"""Negative controls for room-table traces. No original assets required."""

from unittest import TestCase

from ban_list_history import check_request


class RequestTrace(TestCase):
    def test_duplicate_address_still_attempts_insertion(self):
        args = (5, [60, 41], [1, 1, 0, -1, 0])
        address = "2001:db8::14"
        check_request(*args, [address], address)
        with self.assertRaisesRegex(ValueError, "inserted address"):
            check_request(*args, [], address)
        with self.assertRaisesRegex(ValueError, "inserted address"):
            check_request(*args, ["192.0.2.1"], address)

    def test_missing_player_still_looks_up_leader(self):
        check_request(2, [99, 41], [1, 1, 0], [], None)
        for keys in ([99], [41, 99], [99, 99]):
            with self.assertRaisesRegex(ValueError, "key order"):
                check_request(2, keys, [1, 1, 0], [], None)

    def test_shared_loan_count_is_restored(self):
        check_request(1, [64, 41], [3, 3, 2], [], None)
        for trace in ([3, 4, 2], [3, 3, 0], [3, 2, 3, 2]):
            with self.assertRaisesRegex(ValueError, "borrow sequence"):
                check_request(1, [64, 41], trace, [], None)

    def test_empty_clear_still_takes_exclusive_loan(self):
        check_request(9, [], [-1, 0], [], None)
        with self.assertRaisesRegex(ValueError, "borrow sequence"):
            check_request(9, [], [], [], None)

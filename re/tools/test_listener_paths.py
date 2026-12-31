"""Checks for old and new listener call graphs without any network or game files."""

import unittest

from listener_paths import BIND, LISTEN, listener_paths


class ListenerPaths(unittest.TestCase):
    def setUp(self):
        self.rows = {
            (1, BIND): [2, 3],
            (2, LISTEN): [4],
            (3, LISTEN): [4],
            (2, "<str as std::net::socket_addr::ToSocketAddrs>::to_socket_addrs"): [5],
            (
                3,
                "<alloc::string::String as std::net::socket_addr::ToSocketAddrs>::to_socket_addrs",
            ): [6],
        }

    def resolve(self):
        return listener_paths(1, lambda caller, name: self.rows.get((caller, name), []))

    def test_specializations_do_not_depend_on_address_order(self):
        self.assertEqual(self.resolve(), (2, 3))
        self.rows[1, BIND].reverse()
        self.assertEqual(self.resolve(), (2, 3))

    def test_previous_pair_keeps_two_calls_to_one_symbol(self):
        self.rows[1, BIND] = [2, 2]
        self.assertEqual(self.resolve(), (2, None))
        for conflicting in ([], [2], [2, 2, 2]):
            with self.subTest(conflicting), self.assertRaises(AssertionError):
                self.rows[1, BIND] = conflicting
                self.resolve()

    def test_reject_distinct_or_missing_inner(self):
        for inner in ([], [5], [4, 4]):
            with self.subTest(inner), self.assertRaises(AssertionError):
                self.rows[3, LISTEN] = inner
                self.resolve()

    def test_reject_mixed_converters(self):
        convert = "<str as std::net::socket_addr::ToSocketAddrs>::to_socket_addrs"
        self.rows[3, convert] = [5]
        with self.assertRaises(AssertionError):
            self.resolve()
        del self.rows[2, convert]
        with self.assertRaises(AssertionError):
            self.resolve()
        del self.rows[3, convert]
        with self.assertRaises(AssertionError):
            self.resolve()


if __name__ == "__main__":
    unittest.main()

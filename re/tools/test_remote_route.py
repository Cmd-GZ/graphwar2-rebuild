"""Positive and negative controls for the Linux remote route resolver."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import remote_route as route


class RemoteRouteTests(unittest.TestCase):
    def test_standalone(self):
        for name in (route.REMOTE, route.INJECTED):
            table = SimpleNamespace(symbols=[(3, name), (6, name + "::{closure#0}")])
            self.assertEqual(route.standalone(table), 3)
        for name in (
            route.CALL_ONCE,
            route.REMOTE + "::<other>",
            route.REMOTE.replace("gw2_rebuild", "other"),
        ):
            self.assertIsNone(route.standalone(SimpleNamespace(symbols=[(3, name)])))

    def test_multiple_routes_fail(self):
        for other in ((6, route.REMOTE), (6, route.INJECTED), (3, route.INJECTED)):
            table = SimpleNamespace(symbols=[(3, route.REMOTE), other])
            with self.assertRaisesRegex(AssertionError, "ambiguous remote route"):
                route.standalone(table)

    def test_inline_root_borrow(self):
        def lookup(calls, name):
            table = SimpleNamespace(
                symbols=[
                    (1, "<godot_cell::cell::GdCellInner<X>>::borrow_mut"),
                    (2, name),
                ]
            )
            with patch.object(
                route, "decode", return_value=([], dict(enumerate(calls)))
            ):
                return route.inline_root_borrow(table, 7)

        for name in (route.ROW, route.REMOTE, route.INJECTED):
            self.assertEqual(lookup([None, 1, 2, 1], name), 1)
        for calls in ([2, 1], [1, 1, 2]):
            with self.assertRaisesRegex(AssertionError, "root mutable borrow"):
                lookup(calls, route.ROW)
        with self.assertRaisesRegex(ValueError, "missing join call"):
            lookup([1, None], route.CALL_ONCE)


if __name__ == "__main__":
    unittest.main()

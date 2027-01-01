"""Check exact grid callback pairs, inlined calls and borrow boundaries."""

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from grid_item_lookups import inline_items
from node_query_sites import CONTROL, SCREEN_HOST, SCREEN_REFRESH, skin_route
from player_grid_methods import matches
from player_node_misses import Player


class GridDesktop(unittest.TestCase):
    def test_skin_route(self):
        required = [(1, CONTROL + "::skin_button_pressed"), (2, SCREEN_REFRESH)]
        outer = CONTROL + "::load_skins"
        pairs = [
            [
                (3, outer + ("::" + args if args else "") + "::{closure#0}"),
                (
                    4,
                    f"<{outer}{args}::{{closure#0}} as core::ops::function::FnOnce<(&str,)>>"
                    "::call_once::{shim:vtable#0}",
                ),
            ]
            for args in ("", f"<{SCREEN_HOST}>")
        ]
        for pair, other in (pairs, pairs[::-1]):
            self.assertEqual(skin_route(required + pair), ((3, 4), 1, 2))
            for invalid in (
                pair[:1],
                pair[1:],
                pair + other[:1],
                pair + other[1:],
                pair[:1] + other[1:],
                pair[:1] + [(3, pair[1][1])],
                [(3, pair[0][1].replace("#0", "#1")), pair[1]],
            ):
                with self.assertRaises(ValueError):
                    skin_route(required + invalid)

    def test_method(self):
        player = Player.__new__(Player)
        method = "update_buttons_background"
        key = CONTROL + "::" + method
        old = key + f"::<{SCREEN_HOST}>"
        player.symbols = [
            (9, n)
            for n in (
                "x" + key,
                key + "_in_vbox",
                key + "::{closure#0}",
                old.replace("live::", "fake::"),
                old + "::<bad>",
            )
        ]
        self.assertFalse(any(matches(n, method) for _, n in player.symbols))
        with self.assertRaises(ValueError):
            player.method(method)
        player.symbols.append((1, old))
        self.assertEqual(player.method(method), 1)
        player.symbols.append((1, key))
        with self.assertRaises(ValueError):
            player.method(method)

    def test_inline_items(self):
        ops = [
            (i, 1, *data)
            for i, data in enumerate(
                [
                    ("call", "ctor"),
                    ("cmp", "qword ptr [r12 + 0x10], 0"),
                    ("inc", "rax"),
                    ("mov", "qword ptr [rbx + 0x10], rax"),
                    ("lea", "rax, [rbx + 0x18]"),
                    ("mov", "qword ptr [rsp + 0x20], rax"),
                    ("mov", "rax, qword ptr [r12 + 0x28]"),
                    ("call", "skin"),
                    ("call", "face"),
                    ("call", "hat"),
                    ("lea", "rsi, [rsp + 0x20]"),
                    ("call", "update"),
                    ("dec", "qword ptr [rbx + 0x10]"),
                    ("inc", "qword ptr [r12 + 0x10]"),
                    ("call", "replay"),
                ]
            )
        ]
        refs = [
            (1, CONTROL + "::new"),
            (
                2,
                "<gw2_rebuild::GraphwarNodes>::get_node_by_name::<godot::VBoxContainer>",
            ),
            (3, "<gw2_rebuild::GraphwarReplayScreenControl>::new"),
        ]

        def calls(m, entry, target):
            return [(ops, i) for i in {1: [0], 2: [7, 8, 9], 3: [14], 4: [11]}[target]]

        with patch("grid_item_lookups.calls", calls):
            for args in ("", f"::<{SCREEN_HOST}>"):
                update = (4, CONTROL + "::update_buttons_background" + args)
                m = SimpleNamespace(symbols=refs + [update])
                frame = inline_items(m, ops)
                self.assertEqual(
                    (frame.start, frame.entry, frame.after, frame.host), (1, 6, 12, 32)
                )
                with self.assertRaises(ValueError):
                    inline_items(m, ops[:12] + [(12, 1, "nop", "")] + ops[13:])
                m.symbols = refs
                with self.assertRaises(ValueError):
                    inline_items(m, ops)


if __name__ == "__main__":
    unittest.main()

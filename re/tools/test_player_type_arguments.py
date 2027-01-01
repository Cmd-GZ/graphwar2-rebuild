"""Type-argument controls independent of installed players or macOS releases."""

import unittest

import player_type_arguments as host


class SourceShape(unittest.TestCase):
    key = "graphwar_player_screen_control", host.GRID, "load_items", ""

    def test_closures_and_owners_are_distinct(self):
        cases = {
            "<sample::modname::Owner>::tick": (None, None, None),
            "<sample::modname::Owner<S>>::tick": ("<S>", None, None),
            "<sample::modname::Owner>::tick::<S>::{closure#0}": (
                None,
                "::<S>",
                "::{closure#0}",
            ),
            "<sample::modname::Owner>::tick::<Gd<Foo>, Gd<Bar>>": (
                None,
                "::<Gd<Foo>, Gd<Bar>>",
                None,
            ),
        }
        for name, args in cases.items():
            match = host.SHAPE.fullmatch(name)
            self.assertEqual((match[4], match[6], match[7]), args)
        for name in (
            "<sample::modname::Owner as Trait>::tick",
            "sample::modname::tick",
            "<sample::modname::Owner>::tick::{closure#1}::{closure#0}",
        ):
            self.assertIsNone(host.SHAPE.fullmatch(name))

    def test_dropped_or_ambiguous_is_not_plain(self):
        typed = (None, "::<S>", False, 1)
        for hits, classification in (
            ([], "missing"),
            ([typed, typed], "ambiguous"),
            ([(None, None, False, 2)], "ambiguous"),
            ([(None, None, True, 1)], "plain+llvm"),
            ([typed], "typed"),
            ([(None, "::<S>", True, 1)], "typed+llvm"),
            ([(None, None, False, 1)], "plain"),
        ):
            counts, args = host.compare({self.key}, {self.key: hits})
            self.assertEqual(counts, {("direct", classification): 1})
            self.assertEqual(self.key in args, classification.startswith("typed"))

    def test_argument_value_and_owner_are_checked(self):
        expected = host.observed_arguments()
        bad = (f"<{host.HOST}>", None, False, 1)
        for wrong in [bad, (None, "::<Other>", False, 1), (None, None, False, 1)]:
            with (
                self.subTest(wrong=wrong),
                self.assertRaisesRegex(ValueError, "type arguments"),
            ):
                items = {k: [v + (1,)] for k, v in expected.items()}
                items[self.key] = [wrong]
                host.check_baseline(set(items), items)

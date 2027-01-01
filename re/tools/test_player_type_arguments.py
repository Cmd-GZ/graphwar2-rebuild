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

    def test_grid_changes_need_every_body(self):
        before = {
            key: [(*value, 1)] for key, value in host.observed_arguments().items()
        }
        plain = (None, None, False, 1)
        llvm = (None, None, True, 1)
        extra = [
            (
                "polish_notation_converter",
                "PolishNotationConverter",
                "reorder_recursive",
                "",
            ),
            *(
                (
                    "graphwar_target_manager",
                    "GraphwarTargetManager",
                    "subscribe_to_events_event_handler",
                    f"::{{closure#{i}}}",
                )
                for i in range(2)
            ),
        ]
        before.update({key: [llvm] for key in extra})
        after = before.copy()
        for key in after:
            if key[1] == host.GRID or key in extra:
                after[key] = [llvm if key[-1] and key not in extra else plain]
        keys = set(before)
        grid = host.check_grid_delta(keys, before, after)
        self.assertEqual(len(grid), 10)
        for key in [*grid, *extra]:
            for bad in ([], [plain, plain], [(*plain[:3], 2)], before[key]):
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    host.check_grid_delta(keys, before, {**after, key: bad})
        non_grid = ("effect_drawer", "EffectData", "new", "")
        with self.assertRaises(ValueError):
            host.check_grid_delta(keys, before, {**after, non_grid: [plain]})

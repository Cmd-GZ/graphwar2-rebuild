"""Pin both destructor edges, independently of the symbol selected by codegen."""
import unittest

from replay_storage_pair import godot_method, recorder_drop_site


class GodotMethodTests(unittest.TestCase):
    def test_linked_dependency_and_actual_io_edges(self):
        owner = "godot_core::gen::classes::file_access::re_export::FileAccess"
        symbols = [(1, f"<{owner}>::close"), (2, f"{owner}::close"), (3, "FileAccess::close")]

        def choose(calls, legacy):
            return godot_method(symbols, calls, owner, "close", legacy_dependency=legacy)

        self.assertEqual(choose({1, 3}, False), 1)
        self.assertEqual(choose({2, 3}, True), 2)
        for edges, legacy in (({1, 2}, True), ({2}, False), ({3}, True), (set(), True)):
            with self.subTest(edges=edges), self.assertRaises(AssertionError):
                choose(edges, legacy)


def fixture(name="drop_glue"):
    event = f"core::ptr::{name}::<gw2_rebuild::graphwar_event::GraphwarEvent>"
    info = f"core::ptr::{name}::<gw2_rebuild::graphwar_game_recorder::EventInfo>"
    return [(1, event), (2, event), (3, info), (4, info + "::extra")]


class RecorderDropTests(unittest.TestCase):
    def test_each_symbol_and_folded_alias(self):
        for name in ("drop_in_place", "drop_glue"):
            symbols = fixture(name)
            for pc in (1, 2, 3):
                with self.subTest(name=name, pc=pc):
                    self.assertEqual(recorder_drop_site(symbols, {pc, 4}, {pc}, name), pc)
            symbols.append((1, symbols[2][1]))
            self.assertEqual(recorder_drop_site(symbols, {1}, {1}, name), 1)

    def test_both_edges_must_be_unique_and_equal(self):
        for producer, save in (
            (set(), {1}), ({1}, set()), ({4}, {4}), ({1}, {2}), ({1}, {3}),
            ({1, 2}, {1}), ({1}, {1, 3}), ({1, 3}, {1, 3}),
        ):
            with self.subTest(producer=producer, save=save), self.assertRaises(AssertionError):
                recorder_drop_site(fixture(), producer, save, "drop_glue")

    def test_compiler_convention_is_not_guessed(self):
        with self.assertRaises(AssertionError):
            recorder_drop_site(fixture("drop_in_place"), {1}, {1}, "drop_glue")

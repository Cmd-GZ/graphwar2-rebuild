"""Negative controls for release sites, source variants and opening order."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from opening_history import (
    INIT,
    ALIVE,
    NEXT,
    STATE,
    edges,
    verify_lines,
    expected_locations,
)
from opening_player import ADVANCE, PLAYERS, SOLDIERS, MUT, Result, compare, alias
from opening_player_layout import check_shape, products


class OpeningHistoryTests(TestCase):
    def test_source_lines_count_references_not_just_distinct_locations(self):
        refs = [(pc, *r) for pc, r in enumerate(expected_locations(INIT, False), 100)]
        self.assertEqual(len(refs), 12)
        self.assertEqual(len({r[1:] for r in refs}), 11)
        self.assertEqual(len(verify_lines(INIT, True, refs)), 12)
        first = next(i for i, r in enumerate(refs) if r[2:] == (233, 49))
        with self.assertRaisesRegex(ValueError, "source locations"):
            verify_lines(INIT, True, refs[:first] + refs[first + 1 :])
        refs[first] = refs[first + 1]
        with self.assertRaisesRegex(ValueError, "duplicate instruction"):
            verify_lines(INIT, True, refs)

    def test_advance_before_state_and_early_initializer(self):
        events = [(1, ALIVE), (2, INIT), (3, NEXT), (4, STATE)]
        self.assertEqual(edges(True, events)[NEXT], 3)
        for old, wrong in (
            (False, events),
            (True, events[:1] + events[2:]),
            (True, [events[i] for i in (0, 1, 3, 2)]),
        ):
            with self.assertRaisesRegex(ValueError, "opening calls"):
                edges(old, wrong)

    def test_initializer_tail_is_not_a_call_from_start_game(self):
        sites = [(100, "G", 459, 22)]
        graph = {
            "open": ("revive", "reset", "initialize", "state"),
            "initialize": ("players", "soldiers", "advance"),
        }
        check_shape("linux96", "candidate-outlined", graph, sites)
        with self.assertRaisesRegex(ValueError, "turn loan"):
            check_shape(
                "linux96", "candidate-outlined", graph, sites + [(105, "G", 460, 22)]
            )
        graph.update(
            open=("revive", "reset", "initialize", "advance", "state"),
            initialize=("players", "soldiers"),
        )
        with self.assertRaisesRegex(ValueError, "opening calls"):
            check_shape("linux96", "candidate-outlined", graph, sites)

    def test_same_packets_do_not_hide_a_second_loan(self):
        def sample(trace):
            return Result(
                (7,),
                (b"one",),
                trace,
                tuple((s, 0, 0) for s in (PLAYERS, SOLDIERS, ADVANCE)),
            )

        first = sample(((ADVANCE,),))
        extra = sample(
            (("TurnManager", "loan", 0), ("TurnManager", "loan", MUT), (ADVANCE,))
        )
        compare("split", first, extra)
        with self.assertRaisesRegex(ValueError, "loan, reference"):
            compare("candidate", first, extra)
        with self.assertRaisesRegex(ValueError, "helper entries"):
            compare("candidate-outlined", first, first)
        with self.assertRaisesRegex(ValueError, "serialized"):
            compare("baseline", first, Result((7,), (b"two",), first.trace, ()))
        with self.assertRaisesRegex(ValueError, "pending"):
            compare("candidate", first, Result((0, 7), first.packets, first.trace, ()))

    def test_empty_tree_is_not_a_pass(self):
        with TemporaryDirectory() as d:
            folder = Path(d)
            (folder / "source").mkdir()
            (folder / "source/Cargo.toml").touch()
            with self.assertRaisesRegex(ValueError, "missing opening product"):
                products(folder, "arm96")

    def test_only_adapt_closure_spellings_of_the_named_method(self):
        name = "gw2_rebuild::graphwar_team_manager::GraphwarTeamManager"
        sample = "<" + name + ">::subscribe_to_events_event_handler::{closure#1}"
        self.assertEqual(
            alias(sample), name + "::subscribe_to_events_event_handler::{{closure}}"
        )
        self.assertEqual(alias(sample + "extra"), sample + "extra")

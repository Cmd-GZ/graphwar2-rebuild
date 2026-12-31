"""Require real distinctions between eager, partial and guarded ending reads."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ending_limit import LIMITS, check_events, examples
from ending_player import FILE, LOCATIONS, compare_code, libraries
from ending_room import G, MUT, STATE, PACKET, Result, inspect, scenarios


class EndingTests(TestCase):
    def test_empty_is_distinct_from_both_living(self):
        cases = examples()
        self.assertEqual([cases[(0, 0), x] for x in LIMITS], [2] * 4)
        self.assertEqual([cases[(1, 1), x] for x in LIMITS], [2, 1, 1, 1])
        bare = ("alive", "write")
        read = ("alive", "read", "write")
        for pair, sequence in [
            ((0, 0), bare),
            ((0, 1), bare),
            ((1, 0), bare),
            ((1, 1), read),
        ]:
            check_events(pair, sequence, "both")
            for wrong in (
                read if sequence == bare else bare,
                ("read", "alive", "write"),
                ("alive", "write", "read"),
            ):
                with self.assertRaises(ValueError):
                    check_events(pair, wrong, "both")
        check_events((0, 0), read, "equal")
        check_events((1, 0), read, "all")
        with self.assertRaises(ValueError):
            check_events((1, 1), read, "unknown")

    def test_missing_team_does_not_hide_life_borrow(self):
        s = list(scenarios())[17]
        self.assertEqual(s.active(), (0, 0))
        head = (
            ("GameState", MUT),
            (STATE,),
            ("state", 6),
            ("queue", MUT),
            ("queue", 0),
            (G + "get_alive_teams",),
            ("Life", 1),
            ("Life", 0),
        )
        nested = (("Life", 1), ("Team", 1), ("Team", 0), ("Life", 0))
        tail = (("winner", 2), ("GameState", 0))
        r = Result(head + nested + tail, 2, (PACKET,))
        self.assertEqual(inspect(s, r, "both", 2), "A")
        for changed in [
            replace(r, packets=()),
            replace(r, packets=(PACKET,) * 2),
            replace(r, winner=1),
            replace(r, trace=head + tail),
            replace(r, trace=head + nested[:2] + nested[2:][::-1] + tail),
            replace(r, trace=head + nested + (("limit", 1),) + tail),
        ]:
            with self.assertRaises(ValueError):
                inspect(s, changed, "both", 2)

    def test_locations_and_calls_survive_normalization(self):
        def build(k):
            pins = [
                (i, FILE, line, col)
                for i, (line, col) in zip(
                    (112, 115, 118, 121, 125), LOCATIONS[k], strict=True
                )
            ]
            return [0] * 163, [(i, i % 11, {"test"}) for i in range(18)], pins

        original = build("original")
        self.assertEqual(compare_code(original, build("candidate"), "candidate"), 163)
        for change in ("body", "pins", "calls", "alias"):
            code, calls, pins = build("candidate")
            if change == "body":
                code[:1] = [4]
            if change == "pins":
                pins[0] = (112, FILE, 492, 14)
            if change == "calls":
                calls[0] = (0, 0, {"other"})
            if change == "alias":
                calls[16] = (16, 7, {"test"})
            with self.assertRaises(ValueError):
                compare_code(original, (code, calls, pins), "candidate")

    def test_controls_required_even_with_both_players(self):
        with TemporaryDirectory() as root:
            for name in ("baseline", "candidate"):
                (Path(root) / (name + ".so")).touch()
            with self.assertRaises(ValueError):
                libraries("arm96", Path(root))
            with self.assertRaises(ValueError):
                libraries("unknown", Path(root))

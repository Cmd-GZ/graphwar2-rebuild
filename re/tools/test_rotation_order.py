"""Negative controls for offset sampling, rotation, and the inlining experiment."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from rotation_layout import (
    compare_sites,
    compare_calls,
    check_owner,
    GAME_REFS,
    TURN_LOCATIONS,
    START,
    PLAYERS,
    SOLDIERS,
    KINDS,
)
from rotation_player import check_events, sequence, libraries, state_signature
from rotation_order import NORMAL, EARLY, ANDROID, expected


class RotationTests(TestCase):
    def test_two_getters_even_with_no_players(self):
        consumed, shift, events = sequence(0, "original")
        self.assertEqual((consumed, shift), (2, 0))
        self.assertEqual([e for e in events if e[0] == "get"], [("get", 64)] * 2)
        self.assertEqual(check_events(0, "candidate", events, (), ()), 2)
        with self.assertRaisesRegex(ValueError, "handle"):
            check_events(0, "candidate", events[1:], (), ())

    def test_put_back_before_reading_the_length(self):
        before = (47, 48)
        after = before[::-1]
        consumed, shift, good = sequence(2, "original")
        self.assertEqual((consumed, shift), (4, 1))
        self.assertEqual(check_events(2, "candidate", good, before, after), 4)
        for name in ("baseline", "joined", "together"):
            _, _, wrong = sequence(2, name)
            with self.subTest(name), self.assertRaisesRegex(ValueError, "handle"):
                check_events(2, "candidate", wrong, before, after)
        with self.assertRaisesRegex(ValueError, "shift"):
            check_events(2, "candidate", good, before, before)

    def test_cursor_advances_by_pairs(self):
        before = (49, 50, 47, 48)
        used, shift, events = sequence(4, "original")
        self.assertEqual((used, shift), (6, 0))
        self.assertEqual(check_events(4, "candidate", events, before, before), 6)
        for change in (("cursor", 5), ("cursor", 7)):
            bad = events.copy()
            bad[bad.index(("cursor", 6))] = change
            with self.assertRaisesRegex(ValueError, "handle"):
                check_events(4, "candidate", bad, before, before)

    def test_full_turn_order_and_repeated_location(self):
        locations = [(a + 222, b) for a, b in TURN_LOCATIONS]
        group = {START: [], PLAYERS: locations[:7], SOLDIERS: locations[7:]}
        self.assertEqual(check_owner("candidate", {PLAYERS: 1}, group), 1)
        self.assertEqual(check_owner("private", {START: 2}, {START: locations}), 2)
        group[PLAYERS][-1], group[SOLDIERS][0] = group[SOLDIERS][0], group[PLAYERS][-1]
        with self.assertRaisesRegex(ValueError, "crossed"):
            check_owner("candidate", {PLAYERS: 1}, group)
        with self.assertRaisesRegex(ValueError, "turn locations"):
            check_owner("private", {START: 2}, {START: locations[:6] + locations[7:]})

    def test_game_references_do_not_float(self):
        game = "src/graphwar_game_state_manager.rs"
        turn = "src/graphwar_turn_manager.rs"
        left = {i: (game, x, y) for i, (x, y, _, _) in GAME_REFS.items()}
        right = {i: (game, a, b) for i, (_, _, a, b) in GAME_REFS.items()}
        for n, (line, col) in enumerate(TURN_LOCATIONS):
            left[n] = (turn, line, col)
            right[n] = (turn, line + 222, col)
        compare_sites(left, right)
        for k in (0, 6, 687, 707):
            f, line, col = right[k]
            for entry in (
                (f, line + 1, col),
                (f, line, col + 1),
                ("src/other.rs", line, col),
            ):
                with self.subTest(k=k, entry=entry), self.assertRaises(ValueError):
                    compare_sites(left, {**right, k: entry})

    def test_call_target_equivalence_and_aliases(self):
        lhs = {1: (100, {"a"}), 2: (100, {"a"}), 3: (120, {"a"})}
        rhs = {1: (30, {"a"}), 2: (30, {"a"}), 3: (40, {"a"})}
        self.assertEqual(compare_calls(lhs, rhs), 2)
        for key, alt in (
            (1, (35, {"a"})),
            (2, (30, {"x"})),
            (3, (30, {"a"})),
            (1, (30, {"a", "b"})),
        ):
            with self.subTest(key=key, alt=alt), self.assertRaises(ValueError):
                compare_calls(lhs, {**rhs, key: alt})
        with self.assertRaisesRegex(ValueError, "moved"):
            compare_calls(lhs, {**rhs, 0: (30, {"a"})})

    def test_arch_specific_order(self):
        self.assertEqual(expected("m57", "arm64"), NORMAL)
        self.assertEqual(expected("m57", "x86_64"), EARLY)
        self.assertEqual(expected("w56", "x86_64"), EARLY)
        self.assertEqual(expected("l57", "x86_64"), NORMAL)
        self.assertEqual(expected("a60", "arm64"), ANDROID)

    def test_distinguish_offset_and_state_changes(self):
        self.assertEqual(state_signature("arm96", "candidate")[4], "CPRLD")
        self.assertEqual(state_signature("arm99", "candidate")[4], "LCPRD")
        for name in ("outline", "joined"):
            self.assertEqual(state_signature("arm96", name)[4], "CPLRD")
            self.assertEqual(state_signature("arm99", name)[4], "CPLRD")
            self.assertEqual(state_signature("win96", name)[4], "LCPRD")

    def test_missing_control_fails(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in KINDS:
                if name != "outline":
                    (root / (name + ".dll")).touch()
            with self.assertRaisesRegex(ValueError, "missing rotation"):
                libraries("win96", root)
            (root / "outline.dll").touch()
            self.assertEqual(set(libraries("win96", root)), set(KINDS))
            with self.assertRaisesRegex(ValueError, "unsupported"):
                libraries("win99", root)

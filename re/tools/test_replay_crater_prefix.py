"""Synthetic input-boundary tests. No private recordings, fixtures or binaries required."""

from hashlib import sha256
import json
import math
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import replay_crater_origins as cr


def event_stream():
    return [
        (0, "FunctionModeInfo", {"function_mode": "NormalFunction"}),
        (0, "PosInfo", {"entity_id": 12, "pos_x": 3.0, "pos_y": 4.0, "radius": 0.5}),
        (0, "PosInfo", {"entity_id": 9, "pos_x": 1.0, "pos_y": 2.0, "radius": 0.5}),
        (1, "TurnCountInfo", {"turn_count": 1}),
        (1, "TurnInfo", {"soldier_id": 9}),
        (2, "FunctionInfo", {"owner_id": 9, "function": "x"}),
        (3, "GameStateInfo", {"game_state": "CalculatingResults"}),
        (
            3,
            "FunctionInfo",
            {"owner_id": 9, "function": "x", "corrected_function": "x"},
        ),
        (3, "FunctionPoints", {"owner_id": 9, "start_x": 1.0, "start_y": 2.0}),
        (3, "GameStateInfo", {"game_state": "ExecutingResults"}),
        (5, "GameStateInfo", {"game_state": "WaitingForFunctions"}),
    ]


def blob(value):
    return NS(read_bytes=lambda: value)


class Alignment(unittest.TestCase):
    def load(self, issue=None):
        # Exercise the actual inventory and join, substituting the outer archive readers.
        name = "g"
        key = (name, 0)
        events = event_stream()
        joined = cr.ph.line([name, 0, 10, 20, []])
        grid = [[[[], []] for _ in cr.br.ROUTES]]
        data = cr.ph.line([key, grid])
        unscored = {}
        if issue == "missing calculation":
            events += events[3:]
        if issue == "incomplete scored":
            events = events[:9]
        if issue == "duplicate score":
            joined += joined
        if issue == "duplicate schedule":
            data += data
        if issue in {"skipped", "reordered", "skip with hole"}:
            events += events[3:]
            if issue == "skip with hole":
                grid[0][0][1].append([0, 4, [1, 2], [1, 2]])
            more = cr.ph.line([[name, 1], grid])
            data = data + more if issue != "reordered" else more + data
            unscored = {"empty": 1}
        baseline = cr.ph.line(
            {"schedule_sha256": sha256(data).hexdigest(), "unscored": unscored}
        )
        args = NS(
            snapshot=None,
            json=None,
            queues=None,
            schedules=blob(data + b" " if issue == "schedule digest" else data),
            joined=blob(joined + b" " if issue == "axis drift" else joined),
        )
        with (
            patch.object(cr.hc, "snapshot", return_value=[NS(name=name)]),
            patch.object(cr.br, "OUT", blob(b"{}")),
            patch.object(cr.joint, "OUT", blob(baseline)),
            patch.object(cr.qt, "OUT", blob(b"{}")),
            patch.object(cr.qt, "audit", return_value=({}, joined)),
            patch.object(
                cr.hr, "reference_inputs", return_value=({key: {}}, {key: {}})
            ),
            patch.object(cr.pc, "read", return_value=events),
        ):
            return cr.load(args)

    def test_order_and_digest(self):
        self.assertEqual(len(self.load()[3]), 1)
        self.assertEqual(len(self.load("skipped")[3]), 2)
        for issue in [
            "schedule digest",
            "axis drift",
            "duplicate score",
            "duplicate schedule",
            "missing calculation",
            "reordered",
            "incomplete scored",
            "skip with hole",
        ]:
            with self.subTest(issue=issue), self.assertRaises((KeyError, ValueError)):
                self.load(issue)


class Opening(unittest.TestCase):
    def forecast(self, events, issue=None):
        # Number of trial combinations in the draft's fixed corpus guard.
        files = [NS(name=f"g{i:03d}") for i in range(282)]
        keys = {f.name: [(f.name, 0)] for f in files}
        raw = {(f.name, 0): {"owners": [9]} for f in files}
        sent = []

        def predict(_, flag, jobs):
            self.assertEqual(flag, "--predict")
            sent.extend(jobs)
            profiles = []
            for i, job in enumerate(jobs):
                # 163 * 16 + 18 * 2 + 101 = 2745 total trials.
                ambiguous = 4 if i < 163 else 1 if i < 181 else 0
                profile = []
                for j, line in enumerate(job["open"]):
                    pos = json.loads(line)["PosInfo"]
                    axes = []
                    for k, bits in enumerate(cr.hc.xy(pos)):
                        if issue == "profile axis" and i == j == k == 0:
                            bits += 1
                        options = [[bits, 2]]
                        if 2 * j + k < ambiguous:
                            options.append([bits + 1, 1])
                        axes.append([bits, options, [bits, bits]])
                    sid = pos["entity_id"]
                    profile.append(
                        [sid + 100 if issue == "profile id" and i == 0 else sid, axes]
                    )
                profiles.append(profile)
            return profiles

        with (
            patch.object(cr.pc, "read", return_value=events),
            patch.object(cr.pc, "invoke", side_effect=predict),
        ):
            openings, turns = cr.open_jobs(files, keys, raw, None)
        return sent, openings["g000"].rank, turns["g000", 0]

    def test_projected_input_is_setup_only(self):
        events = event_stream()
        jobs, rank, turn = self.forecast(events)
        self.assertEqual(turn, ("NormalFunction", (0,), False))
        self.assertEqual(set(jobs[0]), {"open"})
        expected = [
            {"PosInfo": dict(pos_x=x, pos_y=y, radius=0.5, entity_id=i)}
            for i, (x, y) in enumerate([(1.0, 2.0), (3.0, 4.0)], 1)
        ]
        self.assertEqual([json.loads(s) for s in jobs[0]["open"]], expected)
        events[7][2]["corrected_function"] = "changed after cut"
        events[8][2]["end_y"] = 123
        # A different delayed tail changes only the grader's cutoff flag.
        jobs2, rank2, turn2 = self.forecast(events[:-1])
        self.assertEqual((jobs2, rank2), (jobs, rank))
        self.assertEqual(turn2, (*turn[:2], True))

    def test_announcement_owner(self):
        events = event_stream()
        events[4][2]["soldier_id"] = 12
        events[5][2]["owner_id"] = 12
        with self.assertRaises((AssertionError, ValueError)):
            self.forecast(events)

    def test_announcement_text(self):
        events = event_stream()
        events[7][2]["function"] = "y"
        with self.assertRaises((AssertionError, ValueError)):
            self.forecast(events)

    def test_shot_start(self):
        events = event_stream()
        events[8][2]["start_x"] = math.nextafter(1.0, math.inf)
        with self.assertRaises((AssertionError, ValueError)):
            self.forecast(events)

    def test_opening_predictor_receipt(self):
        for issue in ("profile id", "profile axis"):
            with (
                self.subTest(issue=issue),
                self.assertRaises((AssertionError, ValueError)),
            ):
                self.forecast(event_stream(), issue)


class Prefix(unittest.TestCase):
    @staticmethod
    def rows(points):
        events = event_stream()
        for i, point in enumerate(points):
            for _, kind, v in events[0 if i == 0 else 3 : 7]:
                yield kind, v, None
            yield "EffectInfo", {}, point
            yield "GameStateInfo", {"game_state": "ExecutingResults"}, None

    @staticmethod
    def game(tokens):
        opening = NS(rank=(0, 1))
        return [
            (
                key,
                NS(
                    opening=opening,
                    origins=(0, 1),
                    impacts=((("a", "0"),), (("b", "0"),)),
                ),
            )
            for _, key, _ in tokens
        ]

    def test_lazy_cut(self):
        def guarded():
            for _, kind, data in event_stream()[:7]:
                yield kind, data, None
            self.fail("pulled a result before selecting the first opening")

        cut = next(cr.ph.cuts(self.rows([("a", "0")])))
        choice = next(cr.ph.walk(cr.ph.cuts(guarded()), self.game([cut])))
        self.assertEqual(choice.forced, 0)

    def test_prior_only(self):
        a, b = ("a", "0"), ("b", "0")
        tokens = list(cr.ph.cuts(self.rows([b, b, a])))
        self.assertEqual([t[2] for t in tokens], [None, (b,), (b,)])
        game = self.game(tokens)

        def choices(points):
            return [r.forced for r in cr.ph.walk(cr.ph.cuts(self.rows(points)), game)]

        self.assertEqual(choices([b, b, a]), [0, 1, 1])
        self.assertEqual(choices([b, b, b]), [0, 1, 1])
        self.assertEqual(choices([b, a, a])[:2], [0, 1])
        self.assertEqual(choices([a, b, b])[:2], [0, 0])
        # A synthetic reproduction of the three-window counterexample.
        hits = [{1}, {0, 1}, {1}]
        observed = [
            n in valid for valid, n in zip(hits, choices([b, b, a]), strict=True)
        ]
        self.assertEqual(observed, [False, True, True])
        for fixed in (0, 1):
            self.assertNotEqual([fixed in valid for valid in hits], observed)

    def test_ambiguous_fallback(self):
        op = NS(rank=(0, 1, 2))
        game = [
            (i, NS(opening=op, origins=origins, impacts=impacts))
            for i, (origins, impacts) in enumerate(
                [((0, 1, 2), "ABB"), ((0, 2, 2), "YZZ"), ((0, 1, 2), "QRS")]
            )
        ]
        choices = list(cr.ph.walk([(0, 0, None), (1, 1, "B"), (2, 2, "Z")], game))
        self.assertEqual([r.forced for r in choices], [0, 1, 0])
        self.assertEqual(choices[2].pool, (1, 2))


class Decoder(unittest.TestCase):
    def frames(self, issue=None):
        point = (cr.hc.word(1.0), cr.hc.word(2.0))
        items = [(point, 7), (point, 8)]
        replies = []
        for _, tick in items:
            pair = []
            for queued in (True, False):
                kind = "QueueDestroyObstacle" if queued else "DestroyObstacle"
                fields = dict(pos_x=1.0, pos_y=2.0, radius=0.5)
                if queued:
                    fields["tick"] = tick
                payload = cr.pc.compact({kind: fields}).encode()
                wire = list(len(payload).to_bytes(2, "big") + payload)
                # The two floating-point parsers need not round alike.
                if not (
                    (issue == "split" and not queued)
                    or (issue == "inconsistent" and tick == 8)
                ):
                    fields["pos_x"] = math.nextafter(1.0, math.inf)
                if issue == "bool byte":
                    wire[0] = False
                if issue == "bad size":
                    wire[1] += 1
                if issue == "wrong tick" and queued:
                    fields["tick"] += 1
                pair.append([wire, {kind: fields}])
            replies.append(pair)
        if issue == "swapped":
            replies.reverse()
        with patch.object(cr.pc, "invoke", return_value=replies) as mock:
            result = cr.decode(items, None)
            mock.assert_called_once_with(
                None, "--frames", [{"O": [*p, t]} for p, t in items]
            )
        return result

    def test_paired_receipt(self):
        self.assertEqual(self.frames(), [(cr.hc.word(1.0) + 1, cr.hc.word(2.0))] * 2)
        for issue in ("split", "bad size", "wrong tick", "swapped"):
            with (
                self.subTest(issue=issue),
                self.assertRaises((ValueError, AssertionError)),
            ):
                self.frames(issue)

    def test_boolean_wire_byte(self):
        with self.assertRaises((ValueError, AssertionError)):
            self.frames("bool byte")

    def test_same_input_same_receiver(self):
        with self.assertRaises((ValueError, AssertionError)):
            self.frames("inconsistent")


class History(unittest.TestCase):
    @staticmethod
    def sample():
        grid = [[True, False, False, False], [False] * 4]
        hole = [["hole", 0], 30, [30], 30, [0, 0], [1, 2]]
        a, b = [[], [[0, 30, [0, 0], [1, 2]]]], [[], [[0, 30, [4, 5], [3, 4]]]]
        cases = [(0, 1), (1, 1), (2, 1)]
        tables = {k: [[a] * 4, [b] * 4] for k in cases}
        return (
            cases,
            {k: (k[0], 50, 60, [hole]) for k in cases},
            tables,
            {k: (grid, k[0] // 2, 1) for k in cases},
        )

    def test_changing_can_force_an_impossible_fixed_sequence(self):
        keys, rows, tables, votes = self.sample()
        self.assertEqual(
            cr.selection_history(keys, rows, tables, votes), (0, 2, (0, 2, [0], [1]))
        )
        votes[keys[-1]] = votes[keys[0]]
        self.assertEqual(cr.selection_history(keys, rows, tables, votes), (0, 1, None))

    def test_disappearing_notifications_cannot_supply_a_constraint(self):
        keys, rows, tables, votes = self.sample()
        # All entries deliberately share the same synthetic hole.
        rows[keys[0]][3][0][2].clear()
        self.assertEqual(cr.selection_history(keys, rows, tables, votes), (0, 2, None))

    def test_route_and_winning_center_checked(self):
        keys, rows, tables, votes = self.sample()
        tables[keys[0]][1][3] = tables[keys[0]][0][3]
        with self.assertRaises((ValueError, AssertionError)):
            cr.selection_history(keys, rows, tables, votes)
        keys, rows, tables, votes = self.sample()
        votes[keys[0]][0][1][0] = True
        with self.assertRaises((ValueError, AssertionError)):
            cr.selection_history(keys, rows, tables, votes)

    def test_order_repeat_and_truncation_are_separate(self):
        from collections import Counter, defaultdict

        misses = defaultdict(list)
        total = defaultdict(Counter)
        holes = [(0, 50, [50]), (1, 20, [20, 20])]
        cr.score_window(total, [{"v": False}, {"v": True}], holes, misses, 2)
        self.assertEqual(total["v"], dict(last=1, all=0, full=0))
        cr.score_window(total, [{"v": True}, {"v": True}], holes, misses, 3)
        self.assertEqual(total["v"], dict(last=2, all=1, full=0))
        self.assertFalse(misses)
        with self.assertRaises((ValueError, AssertionError)):
            cr.score_window(total, [{"v": True}], holes, misses, 4)


if __name__ == "__main__":
    unittest.main()

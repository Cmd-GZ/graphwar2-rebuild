"""Synthetic chronological controls. These need no recordings or build tools."""

from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

import prefire_history as ph
import prefire_corpus as pc
import replay_forced_prefix as audit


def axis(v, weight=2):
    x, y = pc.as_u64(v), pc.as_u64(v + 0.25)
    return [x, [[x, weight], [y, 1]], [x, x]]


def fixed(v):
    x = pc.as_u64(v)
    return [x, [[x, 1]], [x, x]]


PROFILE = [[11, [axis(1.0), fixed(3.0)]], [12, [fixed(2.0), axis(4.0, 4)]]]
START = ("GameStateInfo", {"game_state": "CalculatingResults"}, None)
END = ("GameStateInfo", {"game_state": "ExecutingResults"}, None)


def begin(j, owner):
    yield "TurnCountInfo", {"turn_count": j}, None
    if owner:
        yield "TurnInfo", {"soldier_id": owner}, None
        yield (
            "FunctionInfo",
            {"owner_id": owner, "function": "x", "corrected_function": None},
            None,
        )
    yield START


def game(observations, owners=(11, 11, 12)):
    for j, (owner, impact) in enumerate(zip(owners, observations, strict=True)):
        yield from begin(j, owner)
        if impact is None:
            break
        yield (
            "FunctionInfo",
            {"owner_id": owner, "function": "hidden", "corrected_function": "hidden"},
            None,
        )
        yield "DestroyObstacle", {"pos_x": 12345}, None
        if impact:
            yield "EffectInfo", {}, (impact, "4.5")
        yield END


def fake(commands):
    """Predict different impacts for the low bit of the opening index."""
    out = []
    for row in commands:
        if "open" in row:
            out.append(PROFILE)
        elif "trial" in row:
            i = row["trial"][1]
            out.append(PROFILE)
        else:
            x = "2.00" if i % 2 else "1.00"
            out.append(
                [
                    '{"EffectInfo":{"effect_type":"ExplosionEffect","pos_x":'
                    + x
                    + ',"pos_y":4.5,"effect_id":25}}'
                ]
                * len(row["turn"]["shots"])
            )
    return out


class Prefix(TestCase):
    def test_rank_and_digit_order(self):
        raw = deepcopy(PROFILE)
        for v in (1, 2, 3):
            raw[0][1][1] = axis(3.0, v)
            offsets, positions, rank = audit.enumerate_openings(raw)
            old = ph.Opening(raw)
            self.assertEqual(
                (offsets, positions, rank), (old.offset, old.positions, old.rank)
            )

    def test_locks_before_answer_and_no_future_turn_requests(self):
        calls = []
        picks = []
        real = audit.choose

        def decide(*args):
            pick = real(*args)
            picks.append(pick.forced)
            return pick

        def invoke(commands):
            self.assertNotIn("hidden", json.dumps(commands))
            self.assertNotIn("12345", json.dumps(commands))
            if "open" not in commands[0]:
                per_trial = sum("turn" in c for c in commands) // 4
                self.assertEqual(per_trial, len(picks))
                calls.append(per_trial)
            return fake(commands)

        def feed():
            for j, sid in enumerate((11, 11, 12), 1):
                yield from begin(j, sid)
                self.assertEqual(calls, list(range(1, j + 1)))
                yield "FunctionInfo", {"owner_id": sid, "function": "hidden"}, None
                yield "DestroyObstacle", {"pos_x": 12345}, None
                yield "EffectInfo", {}, ("2.00", "4.5")
                yield END

        with patch.object(audit, "choose", decide):
            records, closed = audit.replay(feed(), invoke)
        self.assertEqual(closed, 3)
        self.assertEqual(picks, [0, 1, 0])
        self.assertEqual(records[-1].pick, audit.Pick((1, 3), 2, 0, 1))

    def test_observations_only_affect_subsequent_windows(self):
        def run(*observed):
            rows, _ = audit.replay(game(observed), fake)
            return rows

        base = run("2.00", "2.00", "2.00")
        self.assertEqual(base, run("2.00", "2.00", None))
        self.assertEqual(base[:2], run("2.00", "1.00", "1.00")[:2])
        spelling = run("2.0", "2.00", "2.00")
        self.assertEqual(base[0], spelling[0])
        self.assertEqual(spelling[1].pick.pool, ())
        self.assertEqual(spelling[2].pick.pool, ())

    def test_digest_schema_matches_reference(self):
        events = list(game(("2.00", "2.00", "2.00")))
        records, _ = audit.replay(iter(events), fake)
        opening = ph.Opening(PROFILE)
        tokens = list(ph.cuts(events))
        models = []
        for (_, key, _), (_, req) in zip(
            tokens, list(pc.project((0, k, d) for k, d, _ in events))[1:], strict=True
        ):
            trials = [fake([{"trial": [[], n]}, req])[1] for n in range(4)]
            model = SimpleNamespace(
                opening=opening,
                origins=opening.origins(req["turn"]),
                messages=[ph.visible(t) for t in trials],
                impacts=[tuple(map(ph.explosion, t)) for t in trials],
            )
            models.append((key, model))
        for row, (key, f), choice in zip(
            records, models, ph.walk(tokens, models), strict=True
        ):
            self.assertEqual(row.pick, choice)
            a, b = choice.forced, choice.survivor
            distinct = len({f.messages[n] for n in choice.pool})
            seal = ph.line(
                [
                    key.hex(),
                    [choice.pool, choice.possible, distinct, a, b],
                    f.messages[a],
                    f.messages[b],
                ]
            )
            self.assertEqual(row.locked, seal)

    def test_empty_closed_window_and_incomplete_tail(self):
        rows, closed = audit.replay(game(("", "2.00", None), (0, 11, 11)), fake)
        self.assertEqual(closed, 2)
        self.assertEqual([r.shots for r in rows], [0, 1, 1])
        self.assertEqual([r.pick.forced for r in rows], [0, 0, 1])
        self.assertEqual(audit.replay([], fake), ([], 0))
        with self.assertRaisesRegex(ValueError, "unclosed"):
            audit.replay([*begin(1, 11), *begin(2, 11)], fake)
        with self.assertRaisesRegex(ValueError, "outside"):
            audit.replay([("EffectInfo", {}, ("1", "2"))], fake)

    def test_reject_revised_prior_predictions_and_short_trials(self):
        for cause in ("earlier", "profile", "missing", "impact"):

            def bad(commands):
                rows = fake(commands)
                if len(rows) == 12:
                    if cause == "earlier":
                        rows[1] = []
                    if cause == "profile":
                        rows[0] = []
                    if cause == "missing":
                        rows.pop()
                    if cause == "impact":
                        rows[2] = []
                return rows

            with self.subTest(cause=cause), self.assertRaisesRegex(ValueError, cause):
                audit.replay(game(("2.00", "2.00", "2.00")), bad)

    def test_selected_schedule_preserves_slot_order_and_receiver_bits(self):
        from pathlib import Path

        binary = Path("prefire")
        turns = [{"turn": {"removed": [], "shots": [[11, "x"], [12, "y"]]}}]
        calls = []

        def action(k, v):
            return pc.compact({k: v})

        shots, queues, notices = [], [], []
        for owner, tick, x in [(11, 90, 1.0), (12, 85, 2.0)]:
            point = dict(pos_x=x, pos_y=-3.0)
            shots.append(action("FunctionActive", dict(owner_id=owner, active_tick=60)))
            shots.append(
                action(
                    "EffectInfo",
                    dict(point, effect_type="ExplosionEffect", start_tick=tick),
                )
            )
            queues.append(
                action("QueueDestroyObstacle", dict(point, radius=0.5, tick=tick))
            )
            notices.append(
                pc.compact(
                    dict(
                        tick=tick,
                        event={
                            "DestroyObstacle": dict(
                                point, pos_x=x + 4.44e-16, radius=0.5
                            )
                        },
                    )
                )
            )
        wires = (
            shots + [action("LifeQueuedDeath", dict(entity_id=12, tick=75))] + queues
        )
        sent = dict(teams=[[11, False], [12, True]], mode="NormalFunction", wires=wires)

        def send(path, mode, entries, lib):
            self.assertIsNone(lib)
            calls.append((path.name, mode))
            if mode == "--send-trial":
                self.assertEqual(entries, [{"trial": [[], 3]}, *turns])
                return [PROFILE, sent]
            if path.name == "hole_notices":
                self.assertEqual(entries, [queues])
                return [notices[::-1]]
            self.assertEqual(entries, [sent])
            return [wires]

        with patch.object(audit.br, "call", send):
            selected = audit.selected_schedule(
                binary, [], turns, PROFILE, 3, ph.visible(wires)
            )
        self.assertEqual(
            calls,
            [
                ("prefire", "--send-trial"),
                ("prefire", "--receive"),
                ("hole_notices", "--receive"),
            ],
        )
        self.assertEqual(selected[0], [[12, 75]])
        self.assertEqual([p[:2] for p in selected[1]], [(0, 90), (1, 85)])
        self.assertTrue(all(p[2] != p[3] for p in selected[1]))
        plans = {("file", 1): (3, 4, selected)}
        payload = ph.line([["file", 1], [[[[], []]] * 4] * 3 + [[selected] * 4]])
        result = audit.compare_schedules(plans, payload, sha256(payload).hexdigest())
        self.assertEqual(result, dict(turns=1, life=1, holes=2))
        bad = json.loads(payload)
        bad[1][3][0][1][0][3][0] += 1
        wire = ph.line(bad)
        with self.assertRaisesRegex(ValueError, "selected"):
            audit.compare_schedules(plans, wire, sha256(wire).hexdigest())
        with self.assertRaisesRegex(ValueError, "archive"):
            audit.compare_schedules(plans, wire, sha256(payload).hexdigest())

    def test_scored_and_unscored_binding(self):
        from concurrent.futures import ThreadPoolExecutor
        from pathlib import Path

        files = [Path("game"), Path("empty")]

        def events(path):
            return (
                game(("", "2.00", None), (0, 11, 11)) if path == files[0] else iter(())
            )

        rows, _ = audit.replay(events(files[0]), fake)
        ref = dict(
            sample=dict(
                files=2, empty=1, incomplete=1, batches=1, branch_rows=4, shots=1
            ),
            blind=dict(turns=3, openings=1, branch_turns=12, branches=4),
            forecast_digest=sha256(b"".join(r.locked for r in rows)).hexdigest(),
        )
        with (
            patch.object(ph, "events", events),
            patch.object(ph, "OUT", SimpleNamespace(read_bytes=lambda: ph.line(ref))),
            patch.object(pc, "invoke", lambda exe, mode, req: fake(req)),
            ThreadPoolExecutor(2) as workers,
        ):
            key, chosen, stats, plans = audit.lock(files, "ignored", workers)
        self.assertEqual(key, ref["forecast_digest"])
        self.assertEqual(chosen, {("game", 1): (4, 0, 1)})
        self.assertFalse(plans)
        self.assertEqual(stats["prefix_trial_turns"], 24)

    def test_vote_type_and_route_count_independent_of_digest(self):
        for votes in ([0] * 4, [True] * 3, [False] * 5):
            grid = [votes]
            stamp = sha256(ph.line(["file", 0, 0, 1, grid])).hexdigest()
            with self.assertRaisesRegex(ValueError, "route verdict"):
                audit.compare(
                    {("file", 0): (1, 0, 1)}, [(("file", 0), (grid, 0, 1))], stamp
                )

    def test_archive_binding(self):
        chosen = {("file", 1): (2, 1, 1)}
        grid = [[False] * 4, [True] * 4]
        votes = [(("file", 1), [grid, 1, 1])]
        stamp = sha256(ph.line(["file", 1, 1, 1, grid])).hexdigest()
        audit.compare(chosen, votes, stamp)
        for rows in (
            [],
            votes + votes,
            [(("file", 1), [grid, 0, 1])],
            [(("file", 1), [grid, True, 1])],
            [(("file", 1), [grid[::-1], 1, 1])],
        ):
            with self.assertRaises(ValueError):
                audit.compare(chosen, rows, stamp)


if __name__ == "__main__":
    main()

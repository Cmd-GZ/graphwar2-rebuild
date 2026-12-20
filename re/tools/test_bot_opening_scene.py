"""Negative controls for the isolated bot and life confirmation experiments."""
import copy
import json
import unittest

from bot_opening_scene import CASES, OUT, check_saves, inputs, shot
from id_lifetime_evidence import validate_capture
from life_confirmation_scene import check, expected


def capture():
    lifecycle = []

    def add(kind, tid=8, role="search", **kw):
        lifecycle.append(dict(seq=len(lifecycle), tid=tid, role=role, kind=kind, **kw))

    add("phase_mark", 1, "main", tag="boot_ready")
    add("search_enter")
    for index, value in enumerate(inputs(1)):
        add("search_input", index=index, test_input=value)
    add("search_leave")
    add("phase_mark", 1, "main", tag="scenario_done")
    return dict(stdout="PHASE_MARK boot_ready\nPHASE_MARK scenario_done\n", instrumented=True,
                saw_done=True, script_errors=[], detach_reason=["process-terminated:None"],
                trace=dict(lifecycle=lifecycle, allocs=[], wire_frames=[]))


def example(tick):
    return [
        ("TurnInfo", dict(player_id=12, soldier_id=15)),
        ("FunctionInfo", dict(owner_id=15, function="x", corrected_function=None)),
        ("FunctionFire", dict(soldier_id=15)),
        ("FunctionInfo", dict(owner_id=15, function="x", corrected_function="x + 1")),
        ("FunctionPoints", dict(owner_id=15, start_x=0.0, start_y=1.0, end_x=2.0)),
        ("LifeQueuedDeath", dict(entity_id=17, tick=tick + 4)),
        ("EffectInfo", dict(effect_type="DeathEffect", effect_id=19, start_tick=tick + 4)),
        ("FunctionActive", dict(owner_id=15, active_tick=tick)),
        ("EffectInfo", dict(effect_type="ExplosionEffect", effect_id=20, start_tick=tick + 5)),
        ("LifeInfo", dict(entity_id=17, alive=False)),
    ]


def replay():
    rows = []

    def add(tick, event):
        rows.append(dict(tick=tick, event=event))

    add(1, {"GameStateInfo": {"game_state": "Connecting"}})
    add(5, {"GameStateInfo": {"game_state": "Setup"}})
    add(5, {"GameNameInfo": {"game_name": "test"}})
    for (name, items), tick in zip(expected(), (10, 11, 120, 121, 200, 201), strict=True):
        add(tick, {"GameNameInfo": {"game_name": name}})
        for event in items:
            add({"queued": 90, "waiting": 156}.get(name, tick), event)
    return rows


class BotOpeningTests(unittest.TestCase):
    def test_search_inputs_are_explicit_and_separate_from_other_threads(self):
        validate_capture(capture(), search_inputs=inputs(1))
        for plan in ((), inputs(2), inputs(1)[:-1]):
            with self.assertRaises(ValueError):
                validate_capture(capture(), search_inputs=plan)
        for edit in (dict(tid=1), dict(role="server#1"), dict(index=0), dict(kind="search_leave")):
            sample = capture()
            sample["trace"]["lifecycle"][3].update(edit)
            with self.assertRaises(ValueError):
                validate_capture(sample, search_inputs=inputs(1))
        sample = capture()
        for event in sample["trace"]["lifecycle"]:
            event["tid"] = 1
        with self.assertRaises(ValueError):
            validate_capture(sample, search_inputs=inputs(1))

    def test_only_a_common_clock_shift_is_normalized(self):
        ref = shot(example(11))
        self.assertEqual(ref, shot(example(250)))
        for index, name in ((5, "tick"), (6, "start_tick"), (7, "active_tick"),
                            (8, "start_tick"), (4, "end_x")):
            change = example(250)
            change[index][1][name] += 1
            self.assertNotEqual(ref["sha256"], shot(change)["sha256"])
        bad = example(11)
        bad[2][1]["soldier_id"] = 12
        with self.assertRaises(ValueError):
            shot(bad)
        with self.assertRaises(ValueError):
            shot(example(11)[:-1])

    def test_first_room_effects_explain_the_second_roster(self):
        rows = [json.loads(line) for line in OUT.read_text().splitlines()]
        self.assertEqual(tuple(r["case"] for r in rows), CASES)
        self.assertEqual({len(r["first"]["deaths"]) for r in rows}, {0, 1, 2})
        self.assertEqual(len({r["second"]["sha256"] for r in rows}), 1)
        for r in rows:
            a = r["allocations"]
            self.assertEqual(len(a["hit"]), len(r["first"]["deaths"]))
            self.assertEqual(len(a["explosion"]), 1)
            self.assertEqual(a["hit"] + a["explosion"], r["first"]["effects"])
            ids = r["first"]["effects"] + a["removal"]
            self.assertEqual(ids, list(range(236, 241)))
            self.assertEqual(r["next_soldier"], 230 + 216 + len(ids))
            self.assertEqual(r["search_inputs"], len(inputs(r["case"])))

    def test_only_one_optional_echo_after_death(self):
        def check_deaths(deaths, later=()):
            return check_saves(example(11), [dict(num_events=20, deaths=deaths),
                                             dict(num_events=10, deaths=later)])

        one = [(17, 15)]
        for valid in (one, one * 2, one + [(17, 20)]):
            check_deaths(valid)
        for invalid in ([], one * 3, [(17, 16)], one + [(17, 12)], one + [(18, 15)]):
            with self.assertRaises(ValueError):
                check_deaths(invalid)
        with self.assertRaises(ValueError):
            check_deaths(one, one)

    def test_queued_and_echoed_events_have_distinct_windows(self):
        rows = replay()
        self.assertEqual(check(rows), [10, 120, 200])
        self.assertEqual(len(rows), 35)
        index = next(i for i, r in enumerate(rows) if r["tick"] == 90 and
                     r["event"]["LifeInfo"]["entity_id"] == 16)
        for repeats in (0, 2):
            with self.assertRaises(ValueError):
                check(rows[:index] + [rows[index]] * repeats + rows[index + 1:])
        for r in (90, 156):
            changed = copy.deepcopy(rows)
            next(x for x in changed if x["tick"] == r)["tick"] -= 1
            with self.assertRaises(ValueError):
                check(changed)
        echoed = next(i for i, r in enumerate(rows) if r["tick"] == 120 and "LifeInfo" in r["event"])
        with self.assertRaises(ValueError):
            check(rows[:echoed] + rows[echoed + 1:])


if __name__ == "__main__":
    unittest.main()

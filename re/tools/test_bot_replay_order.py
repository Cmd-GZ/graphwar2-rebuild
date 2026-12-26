"""Negative controls for the two verified Ash pairs and the case-4 save boundaries."""

from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from unittest import TestCase

from bot_replay_order import compare_rooms, project


def sample(second=False):
    wire = [{"NewConnection": {"connection_id": 10}}, {"RankInfo": {"entity_id": 8}}]
    rows = [{"event": {"GameStateInfo": {"game_state": "Connecting"}}, "tick": 1}]

    def send(event, tick=2):
        wire.append(deepcopy(event))
        rows.append({"event": event, "tick": tick})

    for tick in (2, 3):
        send({"NameInfo": {"entity_id": 7, "name": "Guest"}}, tick)
        for entity in (8, 9):
            send({"EntityEffectInfo": {"entity_id": entity, "effect_type": "AshEffect"}}, tick)
        rows.extend(deepcopy(rows[-2:]))
    send({"EndOfTurnInfo": {"time_mode": "Timer3m", "end_of_turn_tick": 10801}}, 3)
    rows[-1]["event"]["EndOfTurnInfo"]["time_mode"] = "Timer1m"
    if not second:
        wire.append({"LifeQueuedDeath": {"entity_id": 8, "tick": 96}})
        send({"FunctionActive": {"owner_id": 7, "active_tick": 60}}, 5)
        send({"EffectInfo": {"effect_id": 33, "pos_x": -0.0, "start_tick": 96}}, 5)
        send({"LifeInfo": {"entity_id": 8, "alive": False}}, 96)
        send({"GameStateInfo": {"game_state": "EndingGame"}}, 193)
        wire.append({"GameStateInfo": {"game_state": "Setup"}})
    return rows, wire


class SaveOrder(TestCase):
    def test_only_compare_between_clocks_after_per_wire_validation(self):
        rows, wire = sample()
        baseline = project(rows, wire)
        for event in wire + [r["event"] for r in rows]:
            if "NameInfo" in event:
                event["NameInfo"]["name"] = "Other"
            for key, name in (
                ("EndOfTurnInfo", "end_of_turn_tick"),
                ("FunctionActive", "active_tick"),
                ("EffectInfo", "start_tick"),
            ):
                if key in event:
                    event[key][name] += 10
        current = project(rows, wire)
        self.assertEqual(current, baseline)
        for event in wire + [r["event"] for r in rows]:
            if "EffectInfo" in event:
                event["EffectInfo"]["start_tick"] += 1
        self.assertNotEqual(project(rows, wire)["grouped"], baseline["grouped"])

    def test_local_permutation_is_reported_without_changing_the_save(self):
        rows, wire = sample()
        a = project(rows, wire)
        rows[4:6] = rows[4:6][::-1]
        before = deepcopy(rows)
        b = project(rows, wire)
        self.assertEqual(before, rows)
        self.assertNotEqual(a["ordered"], b["ordered"])
        self.assertEqual(a["grouped"], b["grouped"])
        self.assertEqual(b["pairs"], {4: [8, 9, 9, 8], 9: [8, 9, 8, 9]})

    def test_remote_order_extra_payload_ash_tick_and_missing_local_rows(self):
        def invalid(change):
            rows, wire = sample()
            change(rows)
            with self.assertRaises(ValueError):
                project(rows, wire)

        invalid(lambda r: r.__setitem__(slice(2, 4), r[2:4][::-1]))
        invalid(lambda r: r[4].update(tick=3))
        invalid(lambda r: r[4]["event"]["EntityEffectInfo"].update(level=2))
        invalid(lambda r: r[5]["event"]["EntityEffectInfo"].update(entity_id=8))
        invalid(lambda r: r[4].update(tick=True))
        invalid(lambda r: r.pop(4))
        invalid(lambda r: r.insert(4, deepcopy(r[4])))
        invalid(lambda r: r.pop())

    def test_timer_name_effect_and_numeric_types_match_own_wire_first(self):
        rows, wire = sample()
        for event, change in [
            ("NameInfo", dict(name="Swapped")),
            ("EndOfTurnInfo", dict(time_mode="Timer3m")),
            ("EndOfTurnInfo", dict(end_of_turn_tick=10802)),
            ("FunctionActive", dict(active_tick=59)),
            ("EffectInfo", dict(start_tick=97)),
            ("EffectInfo", dict(pos_x=0.0)),
            ("LifeInfo", dict(alive=0)),
        ]:
            copy = deepcopy(rows)
            next(r["event"][event] for r in copy if event in r["event"]).update(change)
            with self.subTest(event=event, change=change), self.assertRaises(ValueError):
                project(copy, wire)

    def test_one_optional_echo_does_not_extend_to_other_differences(self):
        rows, wire = sample()
        baseline = project(rows, wire)
        echoed = deepcopy(rows[-2])
        rows.insert(-1, echoed)
        for tick in (96, 97):
            echoed["tick"] = tick
            b = project(rows, wire)
            self.assertEqual(b["ordered"], baseline["ordered"])
            self.assertEqual(b["extra"], [(len(rows) - 2, 8, tick)])
        echoed["tick"] = 95
        with self.assertRaises(ValueError):
            project(rows, wire)
        echoed["tick"] = 96
        with self.assertRaises(ValueError):
            project(rows[:-1] + [echoed, rows[-1]], wire)
        with self.assertRaises(ValueError):
            project(rows, wire[:-3] + wire[-2:])
        with self.assertRaises(ValueError):
            project(rows, wire[:-2] + wire[-3:])

    def test_both_rooms_and_exit_paths_agree_except_for_verified_pairs(self):
        first = project(*sample())
        rows, wire = sample(True)
        second = project(rows, wire)
        sessions = [[first, second] for _ in range(4)]
        with redirect_stdout(StringIO()):
            compare_rooms(sessions)
            rows[1]["event"]["NameInfo"]["entity_id"] = 17
            wire[2]["NameInfo"]["entity_id"] = 17
            sessions[-1][-1] = project(rows, wire)
            with self.assertRaises(ValueError):
                compare_rooms(sessions)

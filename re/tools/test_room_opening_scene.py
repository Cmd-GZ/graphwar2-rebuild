"""Sensitivity checks for the room-opening comparison, without starting Godot."""
import copy
import json
import unittest

from room_opening_scene import OUT, compare_rooms, opening, registration_order, scenarios
from setup_entry_scene import check_requests


def frames(conn=11, name="test", tick=100):
    events = []

    def send(kind, **payload):
        events.append(dict(role="server#1", dir="tx", raw=json.dumps({kind: payload})))

    send("NewConnection", connection_id=conn)
    send("TickReply", current_tick=tick)
    send("GameNameInfo", game_name=name)
    send("NameInfo", entity_id=1, name=name)
    send("AddObstacle", pos_x=0.0, pos_y=0.0, radius=1.0)
    for _ in range(2):
        for player in (1, 2):
            send("PlayerInfo", player_id=player, connection_id=conn)
            send("SoldierInfo", player_id=player, soldier_id=player + 10)
            send("PosInfo", entity_id=player + 10, pos_x=player, pos_y=0.0, radius=0.5)
    send("GameStateInfo", game_state="WaitingForFunctions")
    send("TurnInfo", player_id=1, soldier_id=11)
    send("EndOfTurnInfo", end_of_turn_tick=tick, time_mode="Timer30s")
    return events


class RoomOpeningTests(unittest.TestCase):
    def test_periodic_request_does_not_mask_missing_or_partial_row_actions(self):
        hello = '{"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}'
        tick = '{"TickRequest":{}}'
        group = ['{"' + k + 'Request":{"player_id":7}}'
                 for k in ("ChangeTeam", "RemovePlayer", "AddSoldier", "RemoveSoldier")]
        ok = [hello] + group + [tick] + group * 3 + [tick]
        check_requests(ok, 0, 1)
        for bad in ((ok, 2, 1), (ok, 0, 2), (ok[:-2] + [tick], 0, 1),
                    (ok[:1] + group + ok[1:], 0, 1), (ok[:-1] + ['{"TickRequest":{"extra":0}}', tick], 0, 1)):
            with self.assertRaises(AssertionError):
                check_requests(*bad)

    def test_only_expected_variations_are_ignored(self):
        ref = opening(frames(), 1, 1)
        changed = frames(conn=25, name="another", tick=111)
        changed.pop(1)
        self.assertEqual(opening(changed, 1, 1), ref)
        changed[-1]["raw"] = '{"EndOfTurnInfo":{"end_of_turn_tick":111,"time_mode":"Timer60s"}}'
        self.assertNotEqual(opening(changed, 1, 1)["sha256"], ref["sha256"])
        other = frames()
        other[2], other[3] = other[3], other[2]
        self.assertNotEqual(opening(other, 1, 1)["sha256"], ref["sha256"])

    def test_inconsistent_peer_position_or_turn_is_rejected(self):
        for index, key in ((5, "connection_id"), (7, "pos_x"), (-2, "player_id")):
            with self.subTest(key=key):
                events = frames()
                msg = json.loads(events[index]["raw"])
                next(iter(msg.values()))[key] = 99
                events[index]["raw"] = json.dumps(msg)
                with self.assertRaises(ValueError):
                    opening(events, 1, 1)

    def test_order_roster_and_coordinates_are_separate(self):
        ref = dict(case="a", **opening(frames(), 1, 1))
        changed = copy.deepcopy(ref)
        changed["placement"].reverse()
        changed["positions"].reverse()
        counts = compare_rooms([ref], [changed])
        self.assertEqual(counts["placement_sequence"], 1)
        self.assertEqual(counts["different_positions"], 0)
        changed["positions"][0][1] += 1.0
        self.assertEqual(compare_rooms([ref], [changed])["different_positions"], 1)
        changed["positions"][0][0] = 22
        counts = compare_rooms([ref], [changed])
        self.assertEqual((counts["roster"], counts["common_soldiers"], counts["different_positions"]), (1, 1, 0))

    def test_duplicate_subscription_cannot_borrow_a_later_construction(self):
        trace = dict(
            lifecycle=[dict(seq=n, kind="registration_inner", role="server#1") for n in (0, 3, 4)],
            allocs=[dict(seq=n, role="server#1", cat="event_sub", detail=dict(event=k))
                    for n, k in ((1, "a"), (2, "a"), (5, "b"))],
        )
        self.assertEqual(registration_order(trace, "server#1")[0], [("a", 1), ("a", 0), ("b", 2)])

    def test_fixture_covers_each_input_and_both_rooms(self):
        rows = [json.loads(line) for line in OUT.read_text().splitlines()]
        expected = [(key, i) for key, _, _, cfg in scenarios() for i in range(1, cfg["matches"] + 1)]
        self.assertEqual([(r["case"], r["room"]) for r in rows], expected)
        self.assertEqual(len(rows), 16)
        self.assertEqual(sum(r["notifications"] for r in rows), 2296)
        for row in rows:
            self.assertEqual(row["placement"], [v[0] for v in row["positions"]])
            self.assertRegex(row["sha256"], r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()

"""Synthetic captures. Compare paired turn diagnostics without launching a game."""

import json
import unittest

import paired_turn_scene as p


def capture(order, *, tick=10, radius=1, seed="draw"):
    wire = []

    def emit(outgoing, name, **payload):
        sender, receiver = ("server#1", "main") if outgoing else ("main", "server#1")
        for role, direction in ((sender, "tx"), (receiver, "rx")):
            wire.append(
                dict(
                    role=role,
                    dir=direction,
                    raw=json.dumps({name: payload}),
                    phase="m1_play",
                    seq=len(wire),
                    last_tick=tick,
                )
            )

    emit(True, "NewConnection", connection_id=tick)
    emit(True, "TickReply", tick=tick)
    emit(True, "FunctionActive", owner_id=99, active_tick=tick)
    emit(True, "Position", data=[dict(radius=radius)])
    for player in order:
        emit(False, "FunctionUpdateRequest", player_id=player, function=str(player))
        emit(True, "FunctionInfo", owner_id=player, function=str(player))
    draw = dict(kind="search_input", index=0, test_input=seed, phase="m1_play")
    return dict(
        driver_cfg={}, pin_hash="h", pin_chacha="c", trace=dict(lifecycle=[draw], wire_frames=wire)
    )


class TestPairedTrace(unittest.TestCase):
    def test_interleaving(self):
        left, right = capture([1, 2]), capture([2, 1], tick=20)
        diff = p.diagnose(left, right, 1)
        self.assertTrue(diff["same_driver_pins_and_draws"])
        self.assertTrue(diff["commands"]["same_order_per_player"])
        for name, index, tx in [("commands", 0, 8), ("notifications", 3, 10)]:
            part = diff[name]
            self.assertEqual((part["index"], part["field"]), (index, ["payload", "function"]))
            self.assertTrue(part["same_multiset"])
            self.assertEqual(part["original"][0]["tx"]["seq"], tx)
            self.assertEqual(part["original"][0]["rx"]["seq"], tx + 1)
            self.assertEqual(part["rebuilt"][0]["rx"]["last_tick"], 20)

    def test_numeric_type_and_draw(self):
        diff = p.diagnose(capture([]), capture([], radius=1.0, seed="other"), 1)
        self.assertNotIn("commands", diff)
        self.assertFalse(diff["same_driver_pins_and_draws"])
        self.assertEqual(diff["notifications"]["field"], ["payload", "data", 0, "radius"])
        self.assertFalse(diff["notifications"]["same_multiset"])

    def test_missing_and_unmatched(self):
        a, b = capture([1]), capture([1, 2])
        diff = p.diagnose(a, b, 1)
        self.assertEqual(diff["commands"]["original"], [])
        self.assertEqual(diff["commands"]["field"], ["missing_event"])
        b["trace"]["wire_frames"][-1]["raw"] = "{}"
        with self.assertRaisesRegex(ValueError, "unmatched send and receive"):
            p.diagnose(a, b, 1)


class RecordedOpening(unittest.TestCase):
    def test_reference_and_observed_orders(self):
        from room_order_cases import check_opening

        check_opening()

    def test_first_room_variant_keeps_both_order_and_log_window(self):
        from room_order_cases import check_order, observations

        first, error = observations()["opening_first_room_prefixes"]
        with self.assertRaisesRegex(ValueError, "unexpected matches"):
            check_order(first.replace("224, 449", "225, 449"), error, (4, 0), prefix=219)
        with self.assertRaisesRegex(ValueError, "wrong mismatch window"):
            check_order(first, error.replace("offset 831", "offset 832"), (4, 0), prefix=219)
        with self.assertRaisesRegex(ValueError, "incomplete output"):
            check_order(first, error[:-1], (4, 0), prefix=219)


if __name__ == "__main__":
    unittest.main()

"""Keep track of which opening produced each shot, even if per-shot totals agree."""

import json
from math import inf, nextafter
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import replay_endpoint_projection as ep


class ProjectionSlotTests(unittest.TestCase):
    def run_case(self, *, swap=False, wrong_owner=False, stale=False):
        x = (1.0, nextafter(1.0, inf))
        y = 2.0
        sid = 7
        encode = ep.pc.as_u64

        def axis(v):
            return [encode(v[0]), [[encode(a), 1] for a in v], [encode(v[0])] * 2]

        profile = [[sid, [axis(x), axis((y,))]]]

        def wire(kind, **data):
            return json.dumps({kind: data})

        setup = wire("PosInfo", entity_id=sid, pos_x=x[0], pos_y=y)
        team = wire("TeamInfo", entity_id=sid, team="Team1")
        mode = wire("FunctionModeInfo", function_mode="Normal")
        info = wire("FunctionInfo", owner_id=sid, function="x")
        obs = dict(start_x=x[0], start_y=y)
        hit = dict(pos_x=3.0, pos_y=4.0)
        path = Path("synthetic")
        book, raw = {}, {}
        for turn in range(2):
            book[path.name, turn, 0] = (team, mode, info, sid), obs, hit, b""
            raw[path.name, turn] = {"owners": [sid]}

        def predict(binary, command, requests, library):
            self.assertEqual([r["trial"][1] for r in requests if "trial" in r], [0, 1])
            for n in (0, 1):
                yield profile if not stale or n == 0 else []
                for turn in (0, 1):
                    # Swap *only* turn 1. Both rows still decode to exactly the
                    # same start and the Counter of both assignments is unchanged.
                    idx = 1 - n if swap and turn else n
                    yield dict(
                        mode="Normal",
                        teams=[(sid, False)],
                        wires=[
                            info,
                            wire(
                                "FunctionPoints",
                                owner_id=sid,
                                start_x=x[idx],
                                start_y=y,
                                end_x=3.0,
                            ),
                            wire("FunctionActive", owner_id=sid + int(wrong_owner)),
                            wire(
                                "EffectInfo",
                                effect_type="ExplosionEffect",
                                start_tick=92,
                                **hit,
                            ),
                        ],
                    )

        native = SimpleNamespace(
            preimages=lambda value, vertical, **_: [(y, 1)]
            if vertical
            else [(v, 1) for v in x]
        )
        turns = [(0, {"open": [setup]}), (0, {"turn": 0}), (1, {"turn": 1})]
        with (
            patch.object(ep, "choices", return_value={path.name: {(0, 0), (1, 0)}}),
            patch.object(ep.pc, "read", return_value=[]),
            patch.object(ep.pc, "project", return_value=turns),
            patch.object(ep.br, "call", predict),
            patch.object(
                ep,
                "original_roundtrip",
                lambda _, wire, tag, xyz: (x[0], y, 3.0) if tag == 37 else (3.0, 4.0),
            ),
        ):
            return ep.collect([path], raw, book, native, None, None, None, None)

    def test_one_assignment_through_all_turns(self):
        first, second = self.run_case().values()
        self.assertEqual(first, second)
        self.assertEqual(len(first), 2)
        for flag in ("swap", "stale"):
            with self.subTest(mutation=flag), self.assertRaises(AssertionError):
                self.run_case(**{flag: True})

    def test_effect_belongs_to_activated_owner(self):
        with self.assertRaisesRegex(ValueError, "shot order or count changed"):
            self.run_case(wrong_owner=True)


if __name__ == "__main__":
    unittest.main()

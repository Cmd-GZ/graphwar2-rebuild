"""Synthetic manifests only. No frame, replay or fixture files are opened."""

import copy
import unittest

import frame_capture as capture
from frame_flow import validate_flow


def run(flow="campaign", side="original", **options):
    root = f"/synthetic/{side}"
    triggers = [f"{root}/phase{i}.trigger" for i in (2, 3)]
    data = dict(
        side=side, flow=flow, out=root, steps=[], frames=[], frame_clock="monotonic"
    )
    if options.get("obstacle_replay"):
        data["obstacle_replay_sha256"] = capture.OBSTACLE_SHA256
    if flow in ("match", "endgame"):
        data["match"] = dict(trigger_file=triggers[0])
        if flow == "endgame":
            data["match"].update(trigger_files=triggers, phases=3)
    for screen, steps in capture.steps_for(flow, side, **options):
        for action, arg, *tail in steps:
            if action in ("click", "hold"):
                meta = dict(xy=list(arg), settle_s=tail[-1])
                if action == "hold":
                    meta["hold_s"] = tail[0]
            elif action == "trigger":
                meta = dict(file=triggers[arg or 0])
            else:
                meta = {{"type": "text", "key": "key", "wait": "seconds"}[action]: arg}
            data["steps"].append(dict(screen=screen, action=action, **meta))
        for i in range(1, 4):
            when = 10.0 + len(data["frames"]) * 2 + len(data["frames"]) // 3 * 90
            data["frames"].append(dict(screen=screen, index=i, t_rel_s=when))
    return data


class Flow(unittest.TestCase):
    def test_plans(self):
        for side in ("ours", "original"):
            for flow in (
                "campaign",
                "static",
                "replay",
                "match",
                "endgame",
                "lobby",
                "player-edit",
                "player",
                "setup",
                "connect",
                "matchpop",
                "level",
            ):
                with self.subTest(flow=flow, side=side):
                    m = run(flow, side)
                    screens = [r["screen"] for r in m["frames"][::3]]
                    self.assertEqual(
                        validate_flow(m, screens)["time_status"], "monotonic"
                    )
                    for name in screens:
                        validate_flow(m, [name])

    def test_subset_needs_prefix_steps_but_only_selected_frames(self):
        m = run()
        m["frames"] = m["frames"][6:]
        validate_flow(m, ["shot"])
        m["steps"].pop(0)
        with self.assertRaises(ValueError):
            validate_flow(m, ["shot"])
        m = run()
        validate_flow(m, ["shot", "menu"])
        m["steps"] = m["steps"][:3]
        validate_flow(m, ["prep"])
        m["steps"].append(copy.deepcopy(m["steps"][2]))
        with self.assertRaises(ValueError):
            validate_flow(m, ["prep"])

    def test_action_and_frame_order(self):
        for fault in (
            lambda m: m["steps"][0].update(screen="menu"),
            lambda m: m["steps"][1].update(action="hold"),
            lambda m: m["steps"][1].update(xy=[1, 2]),
            lambda m: m["steps"][-1].update(hold_s=1),
            lambda m: m["frames"][2].update(index=True),
            lambda m: m["frames"].pop(0),
            lambda m: m["frames"].insert(2, m["frames"][2]),
            lambda m: m.update(frames=m["frames"][3:] + m["frames"][:3]),
            lambda m: m.update(
                frames=m["frames"][3:4] + m["frames"][:3] + m["frames"][4:]
            ),
        ):
            m = run()
            fault(m)
            with (
                self.subTest(line=fault.__code__.co_firstlineno),
                self.assertRaises(ValueError),
            ):
                validate_flow(m, ["menu", "shot"])

    def test_side_and_obstacle(self):
        left = run("replay")
        right = run("replay", "ours")
        self.assertNotEqual(left["steps"][1]["xy"], right["steps"][1]["xy"])
        left["steps"][1] = right["steps"][1]
        with self.assertRaises(ValueError):
            validate_flow(left, ["replay_play"])
        sample = run("replay", "ours", obstacle_replay=True)
        validate_flow(sample, ["replay_end"])
        sample["steps"][-1] = right["steps"][-1]
        with self.assertRaises(ValueError):
            validate_flow(sample, ["replay_end"])

    def test_key_text_and_settle(self):
        for action, field, value in (
            ("type", "text", ""),
            ("key", "key", "a"),
            ("click", "settle_s", True),
        ):
            m = run("connect")
            next(s for s in m["steps"] if s["action"] == action)[field] = value
            with self.assertRaises(ValueError):
                validate_flow(m, ["disconnected"])

    def test_trigger_and_custom_wait(self):
        selected = ["endgame_popup"]
        a = run("endgame", "original", endgame_wait=20)
        b = run("endgame", "ours", endgame_wait=20)
        self.assertNotEqual(a["steps"][-2]["file"], b["steps"][-2]["file"])
        self.assertEqual(validate_flow(a, selected), validate_flow(b, selected))
        b["steps"][-1]["seconds"] = 23.5
        self.assertNotEqual(validate_flow(a, selected), validate_flow(b, selected))
        for bad in (-1, None, True, float("inf"), float("nan")):
            b["steps"][-1]["seconds"] = bad
            with self.assertRaises(ValueError):
                validate_flow(b, selected)
        for bad in (a["steps"][-2]["file"], a["match"]["trigger_file"]):
            b = run("endgame", "ours")
            b["steps"][-2]["file"] = bad
            with self.assertRaises(ValueError):
                validate_flow(b, selected)
        m = run("match")
        m["out"] = "/other"
        with self.assertRaises(ValueError):
            validate_flow(m, ["match_play"])
        a["match"].pop("trigger_files")
        with self.assertRaises(ValueError):
            validate_flow(a, selected)

    def test_elapsed_minima(self):
        for seconds, gap in ((0, 2), (4, 0.001), (3.9, 1.2), (4, 1.199998)):
            m = run()
            m["settle_boot_s"] = 4.0
            for i, row in enumerate(m["frames"][:3]):
                row["t_rel_s"] = seconds + i * gap
            with self.subTest(seconds=seconds, gap=gap), self.assertRaises(ValueError):
                validate_flow(m, ["menu"])
        m = run()
        m["settle_boot_s"] = 4.0
        for row, t in zip(m["frames"], (4.0, 5.2, 6.4, 12.4, 13.6, 14.8)):
            row["t_rel_s"] = t
        validate_flow(m, ["menu", "prep"])
        m["frames"][3]["t_rel_s"] = 12.3
        for screens in (["menu", "prep"], ["prep"]):
            with self.assertRaises(ValueError):
                validate_flow(m, screens)

    def test_legacy_zero_and_broken_clocks(self):
        m = run()
        for row in m["frames"]:
            row["t_rel_s"] = -0.0
        with self.assertRaises(ValueError):
            validate_flow(m, ["menu"])
        m.pop("frame_clock")
        self.assertEqual(validate_flow(m, ["menu"])["time_status"], "legacy_unmeasured")
        m["frames"][-1]["t_rel_s"] = 12
        with self.assertRaises(ValueError):
            validate_flow(m, ["menu"])
        for bad in (-1, None, True, 3, 7, 9, float("inf"), float("nan")):
            m = run()
            m["frames"][1]["t_rel_s"] = bad
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_flow(m, ["menu"])
        m = run()
        m.pop("frame_clock")
        self.assertEqual(validate_flow(m, ["menu"])["time_status"], "legacy")
        m["frames"][1].pop("t_rel_s")
        with self.assertRaises(ValueError):
            validate_flow(m, ["menu"])


if __name__ == "__main__":
    unittest.main()

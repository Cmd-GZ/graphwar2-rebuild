"""Synthetic frame_diff CLI tests. No game, user images, capture tool or display needed."""

from contextlib import redirect_stderr
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import frame_capture as fc
from test_frame_flow import run as workflow

try:
    from PIL import Image

    import frame_diff as diff
except ModuleNotFoundError as exc:
    if __name__ == "__main__" or exc.name not in {"PIL", "numpy"}:
        raise
    raise unittest.SkipTest("pixel tests require Pillow and NumPy") from exc


def png(size=(1920, 1160), color="black"):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


BLACK = png()
WHITE = png(color="white")
SMALL = png((960, 580))


def put(root, record, data):
    (root / "frames" / record["file"]).write_bytes(data)
    record.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())


def capture(root, side, screens=("menu",), flow="campaign"):
    (root / "frames").mkdir(parents=True, exist_ok=True)
    manifest = workflow(flow, side)
    manifest.update(
        ok=True,
        frames_per_screen=3,
        frame_gap_s=1.2,
        settle_boot_s=4.0,
        renderer="Synthetic - Using Device 0",
        msaa_2d_unsupported=False,
        game_args=[],
    )
    manifest["frames"] = [f for f in manifest["frames"] if f["screen"] in screens]
    for record in manifest["frames"]:
        record["file"] = f"{record['screen']}_{record['index']}.png"
        put(root, record, BLACK)
    return manifest


def measure(base, screens="menu", *extra):
    args = [
        "--orig",
        str(base / "orig"),
        "--mine",
        str(base / "mine"),
        "--out",
        str(base / "out.tsv"),
        "--json",
        str(base / "out.json"),
    ]
    if screens is not None:
        args.extend(["--screens", screens])
    log = io.StringIO()
    with redirect_stderr(log):
        status = diff.main(args + list(extra))
    return status, json.loads((base / "out.json").read_text()), log.getvalue()


class FrameDiff(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.orig, self.mine = self.base / "orig", self.base / "mine"
        self.a = capture(self.orig, "original", ("menu", "prep", "shot"))
        self.b = capture(self.mine, "ours", ("menu", "prep", "shot"))

    def run_case(self, expected, screens="menu", *extra):
        for root, manifest in ((self.orig, self.a), (self.mine, self.b)):
            if manifest is not None:
                (root / "manifest.json").write_text(json.dumps(manifest))
        status, report, log = measure(self.base, screens, *extra)
        self.assertEqual(status, expected, log)
        self.assertEqual(report["screen_state"], "unverified")
        self.assertEqual(report["exit_code"], status)
        self.assertCountEqual(
            report["compared"] + report["not_compared"], report["requested"]
        )
        self.assertEqual(report["compared_index"], 1)
        if expected == 2:
            self.assertNotIn("Traceback", log)
            self.assertTrue(report.get("errors"), report)
        return report["screens"]

    def test_selected_only(self):
        (self.mine / "frames" / "shot_2.png").unlink()
        rows = self.run_case(0, "prep,menu")
        self.assertEqual(list(rows), ["prep", "menu"])
        self.assertEqual(rows["menu"]["verdict"], "过")
        self.assertEqual(rows["prep"]["noise_floor_mine"]["pairs"], [0, 0, 0])
        rows = self.run_case(2, "shot,menu")
        self.assertTrue(rows["shot"]["verdict"].startswith("未执行"))
        self.assertEqual(rows["menu"]["verdict"], "过")

    def test_default_replay_requires_all_four(self):
        self.a = capture(self.orig, "original", flow="replay")
        self.b = capture(self.mine, "ours", flow="replay")
        for manifest in (self.a, self.b):
            manifest.update(
                replays_seeded=fc.SNAPSHOT_REPLAYS.copy(),
                replay_sha256=fc.frozen_digests(fc.SNAPSHOT_REPLAYS),
            )
        rows = self.run_case(2, None)
        self.assertEqual(
            list(rows), ["menu", "replay_lobby", "replay_play", "replay_end"]
        )
        self.assertTrue(all("未执行" in row["verdict"] for row in rows.values()))
        self.run_case(0, "menu")
        del self.b["replays_seeded"]
        self.run_case(2, "menu")

    def test_complete_replay_auto_and_subset(self):
        screens = ("menu", "replay_lobby", "replay_play", "replay_end")
        self.a = capture(self.orig, "original", screens, "replay")
        self.b = capture(self.mine, "ours", screens, "replay")
        for manifest in (self.a, self.b):
            manifest.update(
                replays_seeded=fc.SNAPSHOT_REPLAYS.copy(),
                replay_sha256=fc.frozen_digests(fc.SNAPSHOT_REPLAYS),
            )
        self.assertEqual(list(self.run_case(0, None)), list(screens))
        self.assertEqual(list(self.run_case(0, "replay_play")), ["replay_play"])
        self.b["replay_sha256"][fc.SNAPSHOT_REPLAYS[0]] = "0" * 64
        self.run_case(2, "replay_play")
        del self.b["replay_sha256"]
        self.run_case(2, "replay_play")
        self.b["replay_sha256"] = fc.frozen_digests(fc.SNAPSHOT_REPLAYS)
        self.b["replays_seeded"].reverse()
        self.run_case(2, "replay_play")

    def test_bad_receipt_preserves_requested_screens(self):
        keys = ["menu", "replay_lobby", "replay_play", "replay_end"]
        self.a = capture(self.orig, "original", keys, "replay")
        self.b = capture(self.mine, "ours", keys, "replay")
        for m in (self.a, self.b):
            m["replays_seeded"] = fc.SNAPSHOT_REPLAYS
        self.assertEqual(list(self.run_case(2, None)), keys)
        self.a = None
        (self.orig / "manifest.json").unlink()
        self.assertEqual(list(self.run_case(2, None)), keys)

    def test_absent_and_failed_manifest(self):
        self.b = None
        self.run_case(2)
        self.b = dict(self.a, side="ours", ok=False)
        self.run_case(2)

    def test_unavailable_or_changed_threshold(self):
        path = self.base / "threshold.txt"
        self.run_case(2, "menu", "--thresholds", str(path))
        path.write_text("changed")
        self.run_case(2, "menu", "--thresholds", str(path))

    def test_separate_capture_directories(self):
        self.a["frames_dir"] = "/renamed"
        folder = self.orig / "old"
        (self.orig / "frames").rename(folder)
        self.run_case(2)
        self.run_case(0, "menu", "--orig-frames", str(folder))

    def test_invalid_wait_and_dimensions(self):
        for key, value in (
            ("settle_boot_s", -1),
            ("settle_boot_s", True),
            ("frames_per_screen", 3.0),
        ):
            with self.subTest(key=key, value=value):
                old = self.a[key]
                self.a[key] = self.b[key] = value
                self.run_case(2)
                self.a[key] = self.b[key] = old

    def test_invalid_requests(self):
        for request in ("", "menu,", "menu,menu", "replay_play"):
            with self.subTest(request=request):
                self.run_case(2, request)

    def test_noncomparable_runs(self):
        for field, value in [
            ("side", "original"),
            ("renderer", "other"),
            ("flow", "replay"),
            ("frames_per_screen", 1),
            ("frame_gap_s", 0),
        ]:
            with self.subTest(field=field):
                self.b[field] = value
                self.run_case(2)
                self.b[field] = "ours" if field == "side" else self.a[field]

    def test_frame_keys_and_hash(self):
        rec = self.b["frames"][1]
        for field, value in [
            ("screen", "prep"),
            ("index", 3),
            ("file", "prep_2.png"),
            ("bytes", 0),
            ("sha256", "stale"),
        ]:
            with self.subTest(field=field):
                rec[field] = value
                self.run_case(2)
                rec[field] = self.a["frames"][1][field]
        self.b["frames"].append(rec)
        self.run_case(2)

    def test_missing_or_replaced_frame(self):
        for root in (self.orig, self.mine):
            for i in range(1, 4):
                path = root / "frames" / f"menu_{i}.png"
                with self.subTest(root=root, index=i):
                    path.unlink()
                    self.run_case(2)
                    path.write_bytes(WHITE)
                    self.run_case(2)
                    path.write_bytes(BLACK)

    def test_bad_png_or_size(self):
        for rec in self.b["frames"][:3]:
            for data in (SMALL, b"not a PNG"):
                with self.subTest(index=rec["index"], invalid=data is not SMALL):
                    put(self.mine, rec, data)
                    self.run_case(2)
                    put(self.mine, rec, BLACK)
        for root, manifest in ((self.orig, self.a), (self.mine, self.b)):
            put(root, manifest["frames"][0], SMALL)
        self.run_case(2)

    def test_differences_vs_noise(self):
        put(self.mine, self.b["frames"][0], WHITE)
        rows = self.run_case(1)
        self.assertEqual(rows["menu"]["l3_diff_px"], 1920 * 1160)
        put(self.mine, self.b["frames"][0], BLACK)
        put(self.mine, self.b["frames"][1], WHITE)
        rows = self.run_case(0)
        self.assertEqual(rows["menu"]["noise_max_mine"], 1)
        self.assertEqual(rows["menu"]["paired_diff_px"], [0, 1920 * 1160, 0])
        self.assertEqual(rows["menu"]["l3_diff_px"], 0)

    def test_missing_pair_metadata(self):
        for field in ("msaa_2d_unsupported", "game_args"):
            with self.subTest(field=field):
                v = self.a.pop(field)
                self.b.pop(field)
                self.run_case(2)
                self.a[field] = self.b[field] = v

    def test_l1_and_l3_exact_boundaries(self):
        def pixels(n, value=1):
            image = Image.new("RGB", (1920, 1160))
            rows, remainder = divmod(n, 1920)
            image.paste((0, 0, value), (0, 0, 1920, rows))
            image.paste((0, 0, value), (0, rows, remainder, rows + 1))
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            return buf.getvalue()

        for n, level, ok, expected, flags in (
            (44544, "l1_ok", True, 1, ()),
            (44545, "l1_ok", False, 1, ()),
            (2227, "l3_ok", True, 0, ()),
            (2228, "l3_ok", False, 1, ()),
            (2226, "l3_ok", True, 0, ("--exclude-rect", "800,100,809,198")),
            (2227, "l3_ok", False, 1, ("--exclude-rect", "800,100,809,198")),
        ):
            with self.subTest(n=n, level=level, flags=flags):
                put(self.mine, self.b["frames"][0], pixels(n))
                row = self.run_case(expected, "menu", *flags)["menu"]
                self.assertEqual(row[level], ok)
                self.assertEqual(row["l3_total_px"], 2226318 if flags else 2227200)
        put(self.mine, self.b["frames"][0], pixels(1, 9))
        row = self.run_case(1, "menu", "--exclude-rect", "0,0,1,1")["menu"]
        self.assertEqual(row["l3_diff_px"], 0)
        self.assertEqual(row["l3_max_channel_diff"], 9)
        self.assertEqual(row["paired_diff_px"], [1, 0, 0])

    def test_invalid_masks_are_incomparable(self):
        for bad in (
            "",
            "1,2,3",
            "0,1,1,inf",
            "0,nan,5,9",
            "0,0,0,1",
            "2,1,1,2",
            "0,0,1921,1160",
            "0,0,1920,1160",
            "0,0,960,1160;960,0,1920,1160",
        ):
            with self.subTest(bad=bad):
                self.run_case(2, "menu", "--exclude-rect", bad)

    def test_match_requires_paired_fixture(self):
        names = ("match_ready", "match_play")
        self.a = capture(self.orig, "original", names, "match")
        self.b = capture(self.mine, "ours", names, "match")
        self.run_case(2, "match_play")
        for m in (self.a, self.b):
            m["match"]["fixture_sha256"] = "a" * 64
        self.run_case(2, "match_play")

        def logs(folder, side, drop=None, payload="{}"):
            phases = [dict(name=n, frames=1) for n in names]
            rows = [
                dict(type="config", side=side, fixture_sha256="a" * 64, phases=phases),
                dict(type="listening"),
                dict(type="accepted"),
            ]
            for i, n in enumerate(names):
                if i:
                    rows.append(dict(type="trigger_seen"))
                rows.extend(
                    [
                        dict(type="phase_begin", phase=n, frames=1),
                        dict(
                            type="send",
                            phase=n,
                            index=1,
                            payload=payload if i else "{}",
                            bytes=4,
                        ),
                        dict(type="phase_done", phase=n),
                    ]
                )
            if drop is not None:
                rows.pop(drop)
            (folder / "serve.jsonl").write_text(
                "".join(json.dumps(r) + "\n" for r in rows)
            )

        logs(self.orig, "original")
        logs(self.mine, "ours")
        self.run_case(0, "match_play")
        report = json.loads((self.base / "out.json").read_text())
        self.assertEqual(
            [row["phase"] for row in report["server"]["sent"]], list(names)
        )
        for i in (0, 1, 2, -4, -3, -2, -1):
            logs(self.orig, "original", drop=i)
            self.run_case(2, "match_play")
        logs(self.orig, "original", payload="[]")
        self.run_case(2, "match_play")
        self.run_case(0, "match_ready")
        logs(self.orig, "original")
        self.a["match"]["fixture_sha256"] = "b" * 64
        self.run_case(2, "match_play")

    def test_seed_checks_sources_and_both_destinations(self):
        src = self.base / "source"
        src.mkdir()
        names = ["123", "321"]
        for n in names:
            (src / n).write_bytes(n.encode())
        expected = {n: fc.file_digest(src / n) for n in names}

        def seed(home):
            return fc.seed_replays("original", home, src, names, expected=expected)

        home = self.base / "home"
        self.assertEqual(seed(home), names)
        for directory in (fc.legacy_replays_dir, fc.user_replays_dir):
            for n in names:
                self.assertEqual(
                    fc.file_digest(Path(directory("original", home)) / n), expected[n]
                )
            dirty = self.base / directory.__name__
            dest = Path(directory("original", dirty))
            dest.mkdir(parents=True)
            (dest / "987").write_bytes(b"prior")
            with self.assertRaises(ValueError):
                seed(dirty)
            self.assertEqual(list(dest.iterdir()), [dest / "987"])
            self.assertEqual((dest / "987").read_bytes(), b"prior")
        (src / "321").write_bytes(b"123")
        other = self.base / "other"
        with self.assertRaises(ValueError):
            seed(other)
        self.assertFalse(other.exists())
        self.assertEqual(
            fc.frozen_digests([fc.OBSTACLE_REPLAY])[fc.OBSTACLE_REPLAY],
            fc.OBSTACLE_SHA256,
        )

    def test_local_capture_inputs(self):
        self.assertTrue(Path(fc.MATCH_SERVER).is_file())
        self.assertTrue(Path(fc.STOP_PLAN_DEFAULT).is_file())
        for name, n in (("match", 2), ("endgame", 3)):
            path = Path(fc.FIXTURES) / f"frame_{name}_events.txt"
            self.assertEqual(fc.count_phases(path), n)

    def test_mismatched_capture_modes(self):
        self.a.update(
            stop_agent=dict(observe=True),
            stops=[dict(screen="menu", stop_kind="observe")],
        )
        self.run_case(2)
        for m in (self.a, self.b):
            m.update(
                stop_agent=dict(observe=False),
                stop_plan=dict(sha256="a" * 64),
                stops=[dict(screen="menu", stop_kind="settle", stop_frozen=True)],
            )
        self.run_case(0)
        self.b["stops"][0]["stop_frozen"] = False
        self.run_case(2)
        self.b["stops"][0]["stop_frozen"] = True
        self.b["stop_plan"]["sha256"] = "b" * 64
        self.run_case(2)

    def test_unmeasured_legacy_frames(self):
        for m in (self.a, self.b):
            m.pop("frame_clock")
            m.pop("settle_boot_s")
            for f in m["frames"]:
                f["t_rel_s"] = -0.0
        self.run_case(0)
        report = json.loads((self.base / "out.json").read_text())
        for side in ("original", "ours"):
            self.assertEqual(report["timing"][side]["time_status"], "legacy_unmeasured")
        self.b["frame_clock"] = "monotonic"
        self.run_case(2)


class TurnRows(unittest.TestCase):
    def test_missing_update_is_distinct_from_an_empty_one(self):
        from turn_prefix_frames import read_updates

        def update(text):
            return dict(
                type="recv",
                name="FunctionUpdateRequest",
                body=dict(player_id=229, function=text),
            )

        first = [dict(type="phase_done", phase="match_ready"), update("")]
        turn = [
            dict(type="phase_done", phase=name)
            for name in ("match_play", "endgame_popup")
        ]
        tail = [dict(type="recv", name="TickRequest"), dict(type="peer_closed")]
        self.assertIsNone(read_updates(first + turn + tail))
        for text in ("", "x+2sin(0x)"):
            self.assertEqual(read_updates(first + turn + [update(text)] + tail), text)
        for malformed in (
            first + turn,
            first + turn + tail[:-1],
            first[:1] + turn + tail,
            first + turn[:1] + [update("x")] + turn[1:] + tail,
            first + turn + [update("x")] * 2 + tail,
            first + turn + tail + [update("x")],
        ):
            with self.assertRaises(ValueError):
                read_updates(malformed)

    def test_only_the_label_specific_caret_is_omitted(self):
        import numpy as np
        from turn_prefix_frames import COLUMNS, matches, row_digest

        base = np.zeros((90, 1630, 3), dtype=np.int16)
        for label, col in COLUMNS.items():
            with self.subTest(label=label):
                row = base.copy()
                x = col - 290
                row[:, x : x + 3] = 238
                self.assertEqual(matches(row, {label: base}), [label])
                self.assertEqual(row_digest(row, label), row_digest(base, label))
                for pos in (x - 1, x + 3, 1629):
                    other = row.copy()
                    other[41, pos, 0] = 1
                    self.assertEqual(matches(other, {label: base}), [])
                    self.assertNotEqual(
                        row_digest(other, label), row_digest(base, label)
                    )


if __name__ == "__main__":
    unittest.main()

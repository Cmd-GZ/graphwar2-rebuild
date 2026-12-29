"""No engine, original library, or live observer required."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import selftest_polygons as diag

TEST = diag.REPO_ROOT / "client" / diag.TEST
GROUPS = diag._selftest_groups(TEST)
IDLE = dict(frames=0, draws=0, submissions=0, openDraws=0, openCalls=0, rows=[])


def console():
    total = 0
    lines = []
    for name, count in GROUPS.items():
        total += count
        lines += [
            f"@@C35_BEGIN {name}",
            f"@@SELFTEST_GROUP {name} checks={count} fails=0 skips=0 total={total}",
        ]
    lines += [
        f"@@SELFTEST_COVERAGE groups={len(GROUPS)} checks={total} expected={total} "
        "missing=0(claimed 0 / degraded 0 / silent 0)",
        f"SELFTEST {total} passed, 0 failed",
        "@@SELFTEST_DONE code=0",
    ]
    return "\n".join(lines)


def sample(kind, n):
    return dict(event="sample", item=dict(kind=kind, ordinal=1, draw=n, frame=1, submission=n))


def snapshot():
    return dict(
        IDLE, frames=3, draws=2, submissions=2, rows=[sample("arrow", 1), sample("effect", 2)]
    )


class SelftestPolygons(unittest.TestCase):
    def test_instrument_only_private_scripts(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tools").mkdir()
            for path in (diag.TEST, diag.RUNNER):
                (root / path).write_bytes((diag.REPO_ROOT / "client" / path).read_bytes())
            diag.instrument(root)
            main = (root / diag.RUNNER).read_text()
            self.assertLess(main.index(diag.START), main.index("root.add_child(main_root)"))
            self.assertLess(main.index("main_root.queue_free()"), main.index(diag.STOP))
            self.assertEqual(
                main.replace(diag.START, "").replace(diag.STOP, ""),
                (diag.REPO_ROOT / "client" / diag.RUNNER).read_text(),
            )
            self.assertEqual(
                (root / diag.TEST).read_text().replace(diag.GROUP, ""), TEST.read_text()
            )
            with self.assertRaises(ValueError):
                diag.instrument(root)
        for text in ("", "aa"):
            with self.assertRaises(ValueError):
                diag.insert_once(text, "a", "b")

    def test_synchronous_window(self):
        diag.validate_snapshot(IDLE, start=True)
        for obj in (None, {}, dict(IDLE, frames=1), dict(IDLE, openCalls=True)):
            with self.assertRaises(ValueError):
                diag.validate_snapshot(obj, start=True)
        diag.validate_snapshot(snapshot(), start=False)
        for name in ("frames", "draws", "submissions", "openCalls", "openDraws"):
            with self.assertRaises(ValueError):
                diag.validate_snapshot(
                    dict(snapshot(), **{name: int(name.startswith("open"))}), start=False
                )

    def test_interval_integrity(self):
        log = console()
        windows = diag.group_windows(log, TEST)
        self.assertEqual([r["name"] for r in windows], list(GROUPS))
        for replacement in ("", "@@C35_BEGIN extra", "@@C35_BEGIN extra\n@@C35_BEGIN boot"):
            with self.assertRaises(ValueError):
                diag.group_windows(log.replace("@@C35_BEGIN boot", replacement), TEST)

    def test_rejection_survives_a_full_assertion_count(self):
        # Mock only the geometry verifier. It must still receive both witnesses
        # and the exact count of diagnostics, including ANSI-wrapped output.
        hit = dict(kind="effect", submission=2, words=[0] * 6)
        geo = SimpleNamespace(
            check_trace=Mock(return_value=[hit]),
            effects=SimpleNamespace(signed_area=lambda words, move: 0.0),
        )
        marker = "@@C35_BEGIN play_flow"
        log = console().replace(marker, marker + "\n\033[31m" + diag.POLYGON_ERROR + "\033[0m")
        capture = snapshot()
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError, "polygon errors=1"):
                diag.analyze(0, log, TEST, Path(d), capture, geo)
            report = json.loads((Path(d) / "report.json").read_text())
        self.assertEqual(report["rejected"][0]["submission"], 2)
        line = report["errors"]["first"][0]
        self.assertEqual(
            (line["previous_group_end"], line["next_group_end"]), ("fire_fx", "play_flow")
        )
        geo.check_trace.assert_called_once_with(capture["rows"], 1, both=True)

    def test_no_silent_pass(self):
        geo = SimpleNamespace(check_trace=Mock(return_value=[]))
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            report = diag.analyze(0, console(), TEST, out, snapshot(), geo)
            self.assertEqual(report["checks"], sum(GROUPS.values()))
            for label in ("submission", "ordinal", "frame", "draw"):
                bad = snapshot()
                bad["rows"][-1]["item"][label] = 20
                with self.assertRaises(ValueError):
                    diag.analyze(0, console(), TEST, out, bad, geo)
            for rc, log, capture in (
                (1, console(), snapshot()),
                (0, console().replace("@@SELFTEST_DONE code=0", ""), snapshot()),
                (0, console() + "\nERROR: extra", snapshot()),
                (0, console(), None),
                (0, console(), IDLE),
            ):
                with self.assertRaises(ValueError):
                    diag.analyze(rc, log, TEST, out, capture, geo)
            self.assertEqual(diag.analyze(0, console(), TEST, out), report)
            with self.assertRaises(ValueError):
                diag.analyze(0, console() + "\n" + diag.POLYGON_ERROR, TEST, out)

    def test_reject_must_follow_its_sample(self):
        capture = snapshot()
        geo = SimpleNamespace(check_trace=Mock(return_value=[]))
        row = deepcopy(capture["rows"][-1])
        row["event"] = "reject"
        capture["rows"].append(row)
        diag.validate_capture(capture, console(), geo)
        row["item"]["frame"] -= 1
        with self.assertRaises(ValueError):
            diag.validate_capture(capture, console(), geo)
        row["item"]["submission"] = 1
        with self.assertRaises(ValueError):
            diag.validate_capture(capture, console(), geo)
        row["item"]["kind"] = "unpaired"
        with self.assertRaises(ValueError):
            diag.validate_capture(capture, console(), geo)

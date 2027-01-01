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

    def test_unverified_draws_keep_the_rejection_observation(self):
        actual = [0, 1, 2, 3, 4, 5]
        rows = [
            dict(event="reject", item=dict(kind="other", submission=3, words=actual), actual=actual),
            dict(event="reject", item=dict(kind="unpaired"), actual=actual),
            dict(event="reject", item=dict(kind="unpaired"), actual=None, vertexCount=4),
        ]
        geo = SimpleNamespace(check_trace=Mock(return_value=[]))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            for i, row in enumerate(rows):
                capture = snapshot()
                capture["submissions"] = 3
                capture["rows"].append(row)
                for log in (console(), console() + "\n" + diag.POLYGON_ERROR, ""):
                    with self.assertRaisesRegex(ValueError, "observer verification failed"):
                        diag.analyze(0, log, TEST, path, capture, geo)
                    saved = json.loads((path / "report.json").read_text())
                    self.assertIn("observer_error", saved)
                    self.assertNotIn("rejected", saved)
                    raw = saved["observed_rejects"]
                    self.assertEqual(raw["count"], 1)
                    expected = dict(row=2, kind=row["item"]["kind"])
                    if i < 2:
                        expected["actual"] = actual
                    else:
                        expected["vertexCount"] = 4
                    if i == 0:
                        expected["sameWords"] = True
                    self.assertEqual(raw["first"], [expected])
        geo.check_trace.assert_not_called()

    def test_failure_details_are_bounded_and_do_not_copy_arbitrary_payloads(self):
        raw = dict(event="reject", item=dict(kind="unexpected"), actual=[False] * 6)
        note = diag.rejected_rows(dict(rows=[raw] * 10))
        self.assertEqual(note, dict(count=10, first=[dict(row=i, kind=None) for i in range(8)]))
        for invalid in (None, [0] * 5, [-1] * 6, [2**32] * 6, [0.0] * 6):
            self.assertFalse(diag.triangle(invalid))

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
        row.update(event="reject", actual=[0] * 6)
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

    def test_unpaired_reject_preserves_backtrace_and_redacts_observer_errors(self):
        actual = [0, 1, 2, 3, 4, 5]
        bt = ["Godot_v4.7.2-stable_linux.x86_64+0x3ba2c28", "libgw2_rebuild.so+0x1234"]
        row = dict(
            event="reject",
            item=dict(kind="unpaired"),
            actual=actual,
            vertexCount=3,
            threadId=42,
            currentKind="other",
            currentSubmission=99,
            drawerKind="effect",
            drawerFrame=7,
            drawerDraw=11,
            backtrace=bt,
        )
        out = diag.rejected_rows(dict(rows=[row]))
        self.assertEqual(
            out,
            dict(
                count=1,
                first=[
                    dict(
                        row=0,
                        kind="unpaired",
                        vertexCount=3,
                        actual=actual,
                        threadId=42,
                        currentSubmission=99,
                        drawerFrame=7,
                        drawerDraw=11,
                        currentKind="other",
                        drawerKind="effect",
                        backtrace=bt,
                    )
                ],
            ),
        )
        bad_row = dict(row, currentKind="PRIVATE", drawerKind="evil", backtrace=["x" * 97], threadId=-1)
        clean = diag.rejected_rows(dict(rows=[bad_row]))["first"][0]
        for dropped in ("currentKind", "drawerKind", "backtrace", "threadId"):
            self.assertNotIn(dropped, clean)
        self.assertEqual(
            diag._redact_observer_msg(dict(type="error", lineNumber=77, description="missing particle")),
            dict(type="error", line=77, description="missing particle"),
        )
        redacted = diag._redact_observer_msg(
            dict(type="error", lineNumber=12, description="Error at /PRIVATE/secret.js:12\nstack")
        )
        self.assertEqual(redacted, dict(type="error", line=12, description="<path-redacted>"))
        self.assertNotIn("PRIVATE", json.dumps(redacted))

    def test_empty_message_and_untrusted_context(self):
        self.assertEqual(diag._redact_observer_msg({"type": "error", "description": ""}), {"type": "error"})
        msg = {"type": "/PRIVATE", "description": "bad address 0x1234"}
        self.assertEqual(diag._redact_observer_msg(msg), {"type": "unknown", "description": "bad address <address>"})
        for frame in ("/PRIVATE", "0x1234", "other-file+0xabc\n", "label+0x123"):
            row = dict(event="reject", item=dict(kind="unpaired"), backtrace=[frame])
            self.assertNotIn("backtrace", diag.rejected_rows(dict(rows=[row]))["first"][0])
        frames = ["anonymous+0x2a", "other-file+0x0", "unknown", "unmapped", "null", "frida-agent+0x7f"]
        row = dict(event="reject", item=dict(kind="other"), backtrace=frames)
        self.assertEqual(diag.rejected_rows(dict(rows=[row]))["first"][0]["backtrace"], frames)

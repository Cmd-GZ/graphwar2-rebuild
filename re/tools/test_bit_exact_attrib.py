"""Single-axis replay baseline checks using synthetic records only."""

import contextlib
import gzip
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import bit_exact_attrib as attrib


class BaselineTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        self.guard, self.dump, self.source = root / "guard", root / "rows", root / "snapshot"
        self.source.mkdir()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(attrib, "GUARDRAILS", self.guard))
        stack.enter_context(mock.patch.dict(os.environ, {"GW2_REQUIRE_REPLAY_SNAPSHOT": ""}))
        self.rows = []
        with gzip.open(self.source / "100", "wt", encoding="utf-8") as f:
            for j in range(3):
                events = [{"GameStateInfo": {"game_state": "CalculatingResults"}}]
                if j != 1:  # The unscored middle window still consumes a batch number.
                    events.append({"FunctionPoints": {"owner_id": 9}})
                    self.rows.append(dict(file="100", batch=j, tick=j, owners=[9], shots=1,
                                          kind_seq_ok=True, content_ok=True, killed=[], order_ok=True,
                                          counter_ok=True, diffs=[], invalid=0, missing=0, extra=0, collapsed=0,
                                          obs_deaths=[], blocked=None, obs_destroy=[]))
                events.append({"GameStateInfo": {"game_state": "ExecutingResults"}})
                for event in events:
                    print(json.dumps(dict(tick=j, event=event)), file=f)
        (self.source / "101").write_bytes(gzip.compress(b""))
        self.rows.append(dict(file="101", error="没有结算批"))
        for name in ("MANIFEST.tsv", "SHA256SUMS"):
            (self.source / name).write_bytes(b"example")
            self.rows.append(dict(file=name, error="第 1 行: json: invalid"))
        self.scores = dict(batches=2, content_ok=2, kind_seq_ok=2, deaths_ok=0,
                           deaths_checked=0, destroy_ok=0, destroy_checked=0)
        self.guard.write_text(json.dumps(dict(corpus=attrib.corpus_record(self.source),
                                              axes=dict(fire=self.scores))), encoding="utf-8")

    def check(self, rows, *, snapshot=True, expected=0):
        self.dump.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        args = ["--json", str(self.dump), "--check-baseline"]
        if snapshot:
            args += ["--snapshot", str(self.source)]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = attrib.main(args)
        self.assertEqual(result, expected, out.getvalue())
        return out.getvalue()

    def test_score_only_mode_is_not_a_frozen_run(self):
        output = self.check(self.rows, snapshot=False)
        self.assertIn("仅单轴汇总", output)
        self.assertNotIn("全部一致", output)
        os.environ["GW2_REQUIRE_REPLAY_SNAPSHOT"] = "1"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as err:
            self.check(self.rows, snapshot=False)
        self.assertEqual(err.exception.code, 2)

    def test_explicit_empty_path_does_not_silently_select_totals(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as err:
            attrib.main(["--json", str(self.dump), "--snapshot", "", "--check-baseline"])
        self.assertEqual(err.exception.code, 2)

    def test_typed_scores_and_details(self):
        first, *rest = self.rows
        for field, value in (("kind_seq_ok", "false"), ("content_ok", "false"),
                             ("content_ok", 1), ("counter_ok", False), ("invalid", 1),
                             ("diffs", [{"path": "EffectInfo.pos_x"}])):
            with self.subTest(field=field):
                self.check([{**first, field: value}, *rest], expected=1)
        self.check([*self.rows[:-2], *self.rows[-2:][::-1]], expected=1)

    def test_same_totals_with_different_inputs_fail(self):
        self.assertIn("快照、输入清单及单轴汇总", self.check(self.rows))
        first, second, *issues = self.rows
        for bad in (
            [first, first, *issues],
            [second, first, *issues],
            [first, dict(second, batch=1), *issues],
            [first, dict(second, tick=9), *issues],
            [first, dict(second, owners=[7]), *issues],
            [first, second, *issues[1:]],
            self.rows[:-1],
        ):
            with self.subTest(rows=bad):
                self.assertIn("输入清单不一致", self.check(bad, expected=1))

    def test_duplicate_keys_are_not_last_write_wins(self):
        args = ["--json", str(self.dump), "--check-baseline", "--snapshot", str(self.source)]
        for bad in ('{"batch":117,"batch":0}', '{"diffs":[{"path":"x","p\\u0061th":"y"}]}'):
            with self.subTest(bad=bad):
                self.check(self.rows)
                self.dump.write_text(self.dump.read_text(encoding="utf-8") + bad, encoding="utf-8")
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(attrib.main(args), 1)
                self.assertIn(f"第 {len(self.rows) + 1} 行：重复字段", out.getvalue())
        self.guard.write_text('{"axes":{},' + self.guard.read_text(encoding="utf-8")[1:],
                              encoding="utf-8")
        self.assertIn("重复字段 'axes'", self.check(self.rows, expected=1))

    def test_ambiguous_inventory_does_not_match(self):
        saved = self.guard.read_text(encoding="utf-8")
        for entry in ("", "0" * 64 + "  100"):
            with self.subTest(entry=entry):
                guard = json.loads(saved)
                guard["corpus"]["files"].insert(0, entry)
                self.guard.write_text(json.dumps(guard), encoding="utf-8")
                self.assertIn("无效条目或同名重复项", self.check(self.rows, expected=1))

    def test_wrong_snapshot_fails_before_score_comparison(self):
        (self.source / "MANIFEST.tsv").write_bytes(b"changed")
        self.assertNotIn("单轴汇总", self.check(self.rows, expected=1))

    def test_check_never_rewrites_guardrails(self):
        saved = self.guard.read_bytes()
        for option in ("--update-baseline", "--update-corpus"):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as err:
                attrib.main(["--json", str(self.dump), "--snapshot", str(self.source),
                             "--check-baseline", option])
            self.assertEqual(err.exception.code, 2)
            self.assertEqual(self.guard.read_bytes(), saved)

    def test_unregistered_value_cannot_match(self):
        guard = json.loads(self.guard.read_bytes())
        del guard["axes"]["fire"]["batches"]
        self.guard.write_text(json.dumps(guard), encoding="utf-8")
        self.assertIn("未设置", self.check(self.rows, expected=1))

    def test_counter_diag_reporting_and_unreadable_rejection(self):
        one_slot = dict(
            effect_slots=1,
            readable_count=1,
            valid_adjacent_pairs=0,
            contiguous_pairs=0,
            skip_count=0,
            skips=[],
            non_monotonic_count=0,
            non_monotonic_pairs=[],
            gap_skips=[],
            gap_non_monotonic=[],
            unreadable_fields=0,
            unreadable_indices=[],
        )
        rows = [
            {**r, "counter_diag": {"ours": one_slot, "observed": one_slot}} if "batch" in r else r
            for r in self.rows
        ]
        out = self.check(rows, expected=0)
        self.assertIn("特效号取号诊断", out)
        self.assertIn("零邻对批 2", out)

        bad_side = {
            **one_slot,
            "effect_slots": 2,
            "unreadable_fields": 1,
            "unreadable_indices": [1],
        }
        bad_rows = [{**rows[0], "counter_diag": {"ours": one_slot, "observed": bad_side}}, *rows[1:]]
        out_bad = self.check(bad_rows, expected=1)
        self.assertIn("effect_id 诊断校验失败", out_bad)


if __name__ == "__main__":
    unittest.main()

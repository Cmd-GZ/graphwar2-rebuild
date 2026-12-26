"""Keep evidence types, address aliases and manual fixes separate."""

import contextlib
import csv
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import hybrid_names
import name_bridge as bridge


def state():
    # A shared source location precedes the one that supports this pair.
    shared = ("src/sample.rs", 10, 17)
    unique = ("src/sample.rs", 12, 9)
    return {
        "a": None,
        "b": None,
        "sym_info": {1: ("graphwarrust::sample::Thing::run", 10, "direct", "")},
        "pair_votes": {1: {77: 1}},
        "anch_a": {1: {shared, unique}},
        "unique": {unique: (1, 77)},
    }


class BridgeTest(unittest.TestCase):
    def test_unique_location_must_have_supported_the_pair(self):
        data = state()
        (row,) = bridge.rows_for_tsv(data)
        self.assertEqual((row["src_line"], row["join_kind"]), (12, "唯一锚"))
        self.assertIn("src/sample.rs:12:9", row["evidence"])

    def test_propagation_never_promotes_a_shared_location(self):
        data = state()
        data.update(pair_votes={}, unique={}, propagated={1: 77})
        (row,) = bridge.rows_for_tsv(data)
        self.assertEqual((row["x86_addr"], row["join_kind"]), ("0x4d", "消去法"))

    def test_manual_keys_and_source_columns(self):
        rows = [
            dict(
                module=m,
                type=t,
                method=method,
                src_file=f,
                src_line=int(n) if n else "",
                x86_addr="",
                join_kind="唯一锚",
            )
            for m, t, method, f, n in bridge.MANUAL_FIXES
        ]
        hits = bridge.apply_manual_fixes(rows)
        bridge.validate_rows(rows, hits)
        for wrong in (hits[1:], hits + [hits[0]]):
            with self.assertRaisesRegex(SystemExit, "人工裁决"):
                bridge.validate_rows(rows, wrong)
        new = next(row for row in rows if row["method"] == "new")
        self.assertEqual(
            (new["x86_addr"], new["src_line"], new["join_kind"]), ("0x519100", "", "构造观测")
        )
        with self.assertRaisesRegex(SystemExit, "源码锚列"):
            bridge.validate_rows([dict(new, src_line="唯一锚")], hits)
        with self.assertRaisesRegex(SystemExit, "重复分配"):
            bridge.validate_rows([new, new], hits)
        with self.assertRaisesRegex(SystemExit, "独立地址"):
            bridge.validate_rows([dict(new, join_kind="内联")], hits)

    def test_check_is_read_only_on_success_and_mismatch(self):
        with (
            tempfile.TemporaryDirectory() as root,
            mock.patch.object(bridge, "MANUAL_FIXES", {}),
            mock.patch.object(bridge, "build", return_value=state()),
            mock.patch.object(bridge, "resolve_funcstarts", return_value=""),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            out = Path(root) / "table.tsv"
            args = ["bridge", "--arm64", __file__, "--x86", __file__, "--out", str(out)]
            with mock.patch.object(sys, "argv", args):
                bridge.main()
            with mock.patch.object(sys, "argv", args + ["--check"]):
                with mock.patch.object(Path, "write_bytes", side_effect=AssertionError("rewrite")):
                    bridge.main()
                out.write_bytes(b"stale")
                with self.assertRaisesRegex(SystemExit, "生成结果"):
                    bridge.main()
                self.assertEqual(out.read_bytes(), b"stale")
                out.unlink()
                with self.assertRaisesRegex(SystemExit, "生成结果"):
                    bridge.main()
                self.assertFalse(out.exists())

    def test_candidate_scores_never_overwrite_the_outer_name(self):
        with tempfile.TemporaryDirectory() as root:
            table = Path(root) / "table.tsv"
            outer = "a\tHandler\tconsume\t0x100\ta.rs\t10\t唯一锚\n"
            alias = "b\tThing\tupdate\t0x100\tb.rs\t17\t内联\n"
            table.write_text(outer + alias, encoding="utf-8")
            self.assertEqual(hybrid_names.load_truth(table), {0x100: ("a", "Handler", "consume")})
            table.write_text(outer + alias.replace("内联", "唯一锚"), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "0x100"):
                hybrid_names.load_truth(table)

    def test_address_map_keeps_the_outer_function(self):
        path = Path(bridge.HERE).parent / "fixtures/name_to_addr.tsv"
        with path.open(encoding="utf-8") as f:
            rows = list(csv.DictReader((line for line in f if not line.startswith("#")), delimiter="\t"))
        owners = [r["method"] for r in rows if r["x86_addr"] == "0x3e2830"]
        self.assertEqual(owners, ["handle_server_remote_event"])
        for method in ("set_color", "report_fired_function"):
            (entry,) = (r for r in rows if r["method"] == method and r["join_kind"] == "内联")
            self.assertEqual(entry["x86_addr"], "")
            self.assertIn("0x3e2830", entry["evidence"])
        (mutation,) = (
            r for r in rows if r["method"] == "mutate_function" and r["type"] == "FunctionRandomizer"
        )
        self.assertEqual((mutation["x86_addr"], mutation["join_kind"]), ("0x4ee3a0", "交叉裁决"))


if __name__ == "__main__":
    unittest.main()

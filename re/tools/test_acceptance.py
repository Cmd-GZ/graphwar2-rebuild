"""Negative controls for the candidate inventory and review receipt."""

import contextlib
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import acceptance as a


class InventoryTests(unittest.TestCase):
    def test_conflicts_and_requirements_are_not_optional(self):
        root = a.ROOT / "re/docs"
        doc = (root / "ACCEPTANCE.md").read_text(encoding="utf-8")
        self.assertEqual(len(a.requirements(doc)), 13)
        for tag in ("R01", "G09"):
            with self.assertRaises(ValueError):
                a.requirements(doc.replace("| " + tag + " |", "| G01 |"))
        doc = (root / "CONFLICTS.md").read_text(encoding="utf-8")
        keys = a.conflicts(doc)
        self.assertEqual(keys["C-23"], "已关闭")
        line = next(line for line in doc.splitlines() if "**C-01（" in line)
        for broken in (
            doc.replace(line, ""),
            doc.replace(next(row for row in doc.splitlines() if "**C-42（" in row), ""),
            doc.replace(next(row for row in doc.splitlines() if "**C-43（" in row), ""),
            doc.replace(next(row for row in doc.splitlines() if "**C-44（" in row), ""),
            doc.replace(next(row for row in doc.splitlines() if "**C-45（" in row), ""),
            doc.replace(next(row for row in doc.splitlines() if "**C-46（" in row), ""),
            doc + "\n**C-47（开放）** | example | A | B | C | D |",
            doc + "\n" + line,
            doc.replace("C-01（", "C-01（未知，"),
        ):
            with self.assertRaises(ValueError):
                a.conflicts(broken)
        k = f"C-{len(keys) + 1:02}"
        self.assertEqual(
            a.conflicts(doc + f"\n| **{k}（开放）** | details |")[k], "开放"
        )

    def test_wrong_ledger_keys_and_width(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "re/fixtures/test.tsv"
            path.parent.mkdir(parents=True)
            for data in (
                "",
                "addr\taddr\n0x1\t0x2",
                "addr\n0x1\n0x1",
                "addr\tb\n0x1",
                "addr\n0X01",
            ):
                path.write_text(data, encoding="utf-8")
                with self.assertRaises(ValueError):
                    a.table(Path(directory), "test")

    def test_misplaced_region_suppression_and_unwind_overlap(self):
        real = a.table
        for name, field, value in (
            ("v3_source_gaps", "status", "closed-typo"),
            ("teamwork_coverage", "audit_verdict", ""),
            ("function_coverage", 6, "F2"),
            ("v2_task_c23_parents", "in_ghidra_13263", "neither"),
            ("v3_task_f2_hrest_rest", "verdict", "automatic"),
            ("low_fde_probes", "fde_end", "0x52a662"),
            ("low_fde_probes", "probe", "f2_long_calls"),
            ("low_fde_probes", "history", "role"),
        ):

            def changed(root, key, *args):
                rows = real(root, key, *args)
                if key == name:
                    if key == "function_coverage":
                        next(r for r in rows.values() if r[6] == "F1")[field] = value
                    else:
                        next(iter(rows.values()))[field] = value
                return rows

            with patch.object(a, "table", changed), self.assertRaises(ValueError):
                a.inventory(a.ROOT)

    def test_probe_inventory_is_not_an_execution_receipt(self):
        _, _, lines = a.inventory(a.ROOT)
        self.assertIn("Low FDE assignments 682 | probe execution NOT RUN", lines)
        real = Path.is_file
        with patch.object(Path, "is_file", lambda p: p.name != "f2_mid.py" and real(p)):
            with self.assertRaisesRegex(ValueError, "missing f2_mid"):
                a.inventory(a.ROOT)

    def test_missing_android_group_stays_in_denominator(self):
        rows = a.table(a.ROOT, "denom_outside", "android_addr")
        pins = {
            key
            for key, r in a.table(a.ROOT, "function_coverage", 0, range(16)).items()
            if r[6] == "F1"
        }
        before = a.android_inventory(rows, pins)
        example = rows["0x390a2c"]
        for state in ("real-missing", "scaffold-only", "implemented-alt"):
            example.update(
                verdict=state + "/denom:no-loc", subclass="no-loc:review", ours_src="—"
            )
            n, groups, pending = a.android_inventory(rows, pins)
            self.assertEqual((n, groups), before[:2])
            self.assertIn(example["src_fn_group"], pending)
        rows["0x3db8a8"]["linux_pair"] = ""
        with self.assertRaises(ValueError):
            a.android_inventory(rows, pins)

    def test_inventory_does_not_sign_off(self):
        def run(*args):
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                return a.main(args)

        self.assertEqual(run("--inventory"), 0)
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(run("--require-ready", "--originals", temp), 2)
        with (
            patch.object(a, "verify_review"),
            patch.object(a, "revision"),
            patch.object(a, "inventory") as inventory,
        ):
            inventory.return_value = ({}, ["C-01"], [])
            args = [
                "--require-ready",
                "--originals",
                "local",
                "--review",
                "review.json",
            ]
            self.assertEqual(run(*args), 1)
            inventory.return_value = ({}, [], [])
            self.assertEqual(run(*args[:3]), 1)
            self.assertEqual(run(*args), 0)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.path = self.base / "review.json"
        self.keys = {"G01": "scope", "R01": "review"}
        self.commit = "a" * 40
        self.form = a.template(self.commit, self.keys)
        self.records = self.form["checks"]
        for key, row in self.records.items():
            report = self.base / f"{key}.txt"
            blob = f"fixture only: {key}".encode()
            report.write_bytes(blob)
            row.update(dict.fromkeys(row, "example"))
            row.update(
                report=report.name, sha256=sha256(blob).hexdigest(), decision="verified"
            )

    def check(self, revision=None):
        self.path.write_text(json.dumps(self.form), encoding="utf-8")
        a.verify_review(self.path, revision or self.commit, self.keys)

    def test_revision_duplicate_and_missing(self):
        self.check()
        with self.assertRaises(ValueError):
            self.check("b" * 40)
        self.path.write_text('{"revision":1,"revision":1}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            a.verify_review(self.path, self.commit, self.keys)
        del self.records["R01"]
        with self.assertRaises(ValueError):
            self.check()

    def test_required_evidence_and_no_blanket_waiver(self):
        for key in a.FIELDS:
            with (
                patch.dict(self.records["G01"], {key: " "}),
                self.assertRaises(ValueError),
            ):
                self.check()
        for kind, extra in (
            ("exception", dict(approval="example", impact="scope")),
            ("bounded", dict(alternatives="experiment")),
        ):
            with patch.dict(self.records["R01"], decision=kind):
                with self.assertRaises(ValueError):
                    self.check()
                self.records["R01"].update(extra)
                self.check()
                with (
                    patch.dict(self.records["G01"], decision=kind, **extra),
                    self.assertRaises(ValueError),
                ):
                    self.check()

    def test_report_integrity_and_confinement(self):
        row = self.records["R01"]
        for name in (str(self.base / "R01.txt"), "../R01.txt", "review.json"):
            with patch.dict(row, report=name), self.assertRaises(ValueError):
                self.check()
        with patch.dict(row, self.records["G01"]), self.assertRaises(ValueError):
            self.check()
        (self.base / "R01.txt").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.check()


if __name__ == "__main__":
    unittest.main()

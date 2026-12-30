"""F3 history checks on the registered cohort and small synthetic controls."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import f3_na_accept as accept
import f3_name_comparison as compare
import f3_unjudgeable as original


class HistoryTests(unittest.TestCase):
    def test_plan_independent_of_working_ledger(self):
        with patch.object(accept, "COV_TSV", "missing"):
            rows = original.read_u37()
        self.assertEqual(len({row["addr"] for row in rows}), 37)
        self.assertEqual(sum(r["subclass"] == "hyb-miss" for r in rows), 19)
        self.assertEqual(sum(r["na"] == "na:std-mono" for r in rows), 15)
        self.assertTrue(accept.P3_TARGETS.keys() <= {r["addr"] for r in rows})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan"
            orig = Path(original.PLAN).read_text(encoding="utf-8")
            for value in ("0x4ebbe0", "0x111111", "missing"):
                path.write_text(orig.replace("0x3b56c0", value), encoding="utf-8")
                with patch.object(original, "PLAN", path), self.assertRaises(ValueError):
                    original.read_u37()

    def test_live_coverage_cannot_masquerade_as_registration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "coverage"
            path.write_bytes(Path(accept.COV_TSV).read_bytes() + b"# changed\n")
            with self.assertRaises(ValueError):
                accept.coverage_rows(path)
            path.write_bytes(b"# empty\n")
            with patch.object(accept, "COV_TSV", path), self.assertRaises(ValueError):
                accept.coverage_rows()

    def test_report_never_overwrites_columns(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            source = Path(tmp) / "archive"
            report = Path(tmp) / "report"
            rows = ["\t".join(f"{i}.{k}" for k in range(23)) for i in range(38)]
            payload = ("\n".join(rows) + "\n").encode()
            source.write_bytes(payload)
            base = ["\t".join(row.split("\t")[:17]) for row in rows]
            original.check_report(source, base, report, prefix=True)
            self.assertEqual(report.read_text().splitlines(), base)
            with self.assertRaises(FileExistsError):
                original.check_report(source, base, source, prefix=True)
            with self.assertRaises(ValueError):
                original.check_report(source, base[::-1], prefix=True)
            with self.assertRaises(ValueError):
                original.check_report(source, rows[:-1])
            self.assertEqual(source.read_bytes(), payload)
            with self.assertRaises(ValueError):
                original.check_report(report, base, prefix=True)

    def test_fde_evidence_requires_both_exact_intervals(self):
        spans = [(0x4EB920, 0x4EB9CB), (0x4EB9D0, 0x4EBBE0), (0x4EBBE0, 0x4EC154)]
        self.assertTrue(accept.r0_agrees(spans, spans))
        for bad in ([], spans[1:], spans[:-1], spans + spans,
                    [(0x4EB920, 0x4EB94B), *spans[1:]], [(0x4EB920, 0x4EB9CC), *spans[1:]]):
            self.assertFalse(accept.r0_agrees(bad, spans))
            self.assertFalse(accept.r0_agrees(spans, bad))

    def test_named_controls_require_rule_name_and_address(self):
        records = [dict(addr=k, t121_rule="R1", t121_name=v) for k, v in accept.P3_TARGETS.items()]

        def run(rows, new_rule="R1", rename=False):
            def adjudicate(w, va, use_r3):
                self.assertFalse(use_r3)
                name = "wrong" if rename else accept.P3_TARGETS[hex(va)]
                return dict(name="graphwarrust::" + name, rule=new_rule)

            with patch.object(original, "adjudicate", adjudicate):
                return accept.control_p3_named8(SimpleNamespace(), {}, rows)["ok"]

        self.assertTrue(run(records))
        self.assertFalse(run([]))
        self.assertFalse(run(records[:-1]))
        self.assertFalse(run(records[1:] + records[-1:]))
        self.assertFalse(run(records, new_rule="R2"))
        self.assertFalse(run(records, rename=True))
        self.assertFalse(run([dict(records[0], t121_rule="R2"), *records[1:]]))
        self.assertFalse(run([dict(records[0], t121_name=""), *records[1:]]))

    def test_macro_family_count_does_not_relax_r4(self):
        first = "a::_::__init::__inner_init"
        second = "b::_::__init::__inner_init"
        r4 = dict(rule="R4", per={"android": {first, second}, "win": {first, second}})
        r1 = dict(rule="R1", name=first, per={"android": {first}, "win": {first}})
        got = original.macro_counts([r4] * 10 + [r1] * 9)
        self.assertEqual(got, dict(n=19, r4=10, family=19, ok=False))
        self.assertTrue(original.macro_counts([r4] * 15 + [r1] * 4)["ok"])
        mixed = dict(rule="R4", per={**r4["per"], "win_old": {"unrelated"}})
        self.assertFalse(original.macro_counts([r4] * 14 + [mixed] + [r1] * 4)["ok"])

    def test_sample_eligibility_and_empty_sets(self):
        w = SimpleNamespace(fde_starts={1, 2, 3}, keys=lambda tag, a: {1} if a == 2 else set(),
                            sides={"linux": SimpleNamespace(universe={1: {}, 2: {}, 3: {}})})
        self.assertEqual(sorted(accept.no_location_sample(w, 2, 17)), [1, 3])
        w.fde_starts = set()
        self.assertFalse(accept.control_n4_random(w, {})["ok"])
        self.assertFalse(accept.control_n5_r9(w, {})["ok"])
        self.assertFalse(accept.control_n1_gap(w, {}, [])["ok"])
        self.assertFalse(accept.control_n3_closure(w, {}, [])["ok"])
        with self.assertRaises(ValueError):
            original.control_p1(w, {5: "missing"})

    def test_two_percent_and_silent_evaluations(self):
        for pop, bound in [(353, 7), (426, 8), (200, 4), (49, 0)]:
            self.assertTrue(accept.within_two_percent(bound, pop))
            self.assertFalse(accept.within_two_percent(bound + 1, pop))
        self.assertFalse(accept.within_two_percent(0, 0))
        w = SimpleNamespace(keys=lambda tag, a: set())
        with patch.object(accept, "r9_verdict", return_value=(None, "", False)):
            stats = accept.control_n2b_r9_f1(w, {}, [["0x123"], ["0x234"]])
        self.assertEqual((stats["pop"], stats["fire"]), (2, 0))

    def test_trait_spelling_and_library_filter_are_independent(self):
        trait = "<graphwarrust::graphwar_root_node::GraphwarRootNode as godot_core::INode>::ready"
        library = "std::sys::backtrace::__rust_begin_short_backtrace"
        self.assertEqual(compare.spelling(trait, True, False), "graphwar_root_node::GraphwarRootNode::ready")
        self.assertEqual(compare.spelling(trait, False, True), accept._norm_cmp(trait))
        self.assertEqual(compare.spelling(library, True, False), library)
        self.assertIsNone(compare.spelling(library, False, True))

    def test_contrast_detects_equal_totals_with_different_errors(self):
        baseline = {i: "hit" for i in range(24)}
        baseline[0x437CE0] = "silent"
        normalized = {**baseline, 0x437CE0: "wrong"}
        filtered = {**baseline, **dict.fromkeys(range(23), "wrong")}
        mixed = {**filtered, 0x437CE0: "wrong"}
        results = dict(baseline=baseline, mixed=mixed, filtered=filtered, normalized=normalized, both=baseline)
        self.assertEqual(compare.contrast(results), set(range(23)))
        filtered[0], filtered[23] = filtered[23], filtered[0]
        with self.assertRaises(ValueError):
            compare.contrast(results)


if __name__ == "__main__":
    unittest.main()

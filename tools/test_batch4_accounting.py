#!/usr/bin/env python3
"""Regression guard: documentary citations must not re-enter F1 as implementations."""
import contextlib
import io
import unittest
from unittest.mock import patch
import tempfile
from pathlib import Path

import impl_audit
import warnings

import function_coverage as fc


class Accounting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()):
            warnings.simplefilter("ignore", ResourceWarning)
            cls.rows = {o['row']['addr']: o for o in fc.build(fc.load_na_ledger_full(), fc.load_android_names())}

    def test_documentary_citations_are_rejected(self):
        for addr in ('0x3b0830', '0x3dee00', '0x3e2830', '0x4500c0',
                     '0x3aafa0', '0x3ab0a0', '0x3ab190', '0x3ab590'):
            with self.subTest(addr=addr):
                row = self.rows[addr]
                self.assertEqual(row['bucket'], 'F3')
                self.assertTrue(row['pin_where'], 'Keep the misleading citation visible for review')
                self.assertIn('人工复核否决', row['judge_method'])

    def test_partial_boundaries_do_not_count_as_complete(self):
        for addr in ('0x46f690', '0x4739c0', '0x474a10', '0x4759f0',
                     '0x475f50', '0x476a20', '0x4780c0'):
            with self.subTest(addr=addr):
                self.assertEqual(self.rows[addr]['bucket'], 'F2')

    def test_original_callback_points_to_its_body(self):
        row = self.rows['0x4c5b50']
        self.assertEqual(row['bucket'], 'F1')
        self.assertTrue(row['pin_where'].startswith('src/graphwar_setup_control.rs:'), row)

    def test_reviewed_target_cannot_silently_fall_back_to_metadata(self):
        with patch.dict(fc.ADDR_TARGETS, {"0x4c5b50": ("src/graphwar_setup_control.rs", "missing_reviewed_callback")}):
            with warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()):
                warnings.simplefilter("ignore", ResourceWarning)
                with self.assertRaisesRegex(ValueError, "审计落点失效"):
                    fc.build(fc.load_na_ledger_full(), fc.load_android_names())

    def test_audit_check_rejects_stale_output_without_overwriting(self):
        with warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()):
            warnings.simplefilter("ignore", ResourceWarning)
            out, rows, idx, _, _ = impl_audit.build_audit()
            impl_audit.adjudicate(rows)
            with tempfile.TemporaryDirectory() as directory:
                stale = Path(directory) / "stale.tsv"
                stale.write_text("deliberately stale\n")
                with patch.object(impl_audit, "OUT_TSV", str(stale)):
                    with self.assertRaisesRegex(SystemExit, "过时"):
                        impl_audit.write_outputs(rows, out, idx, check=True)
                self.assertEqual(stale.read_text(), "deliberately stale\n")

    def test_canonical_types_are_recognized(self):
        for addr in ('0x3c1b40', '0x462c10'):
            with self.subTest(addr=addr):
                self.assertEqual(self.rows[addr]['pin'], 'name')
                self.assertEqual(self.rows[addr]['type_check'], 'ok')


if __name__ == '__main__':
    unittest.main()

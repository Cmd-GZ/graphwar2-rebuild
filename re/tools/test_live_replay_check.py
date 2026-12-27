"""Frozen replay prerequisites for live and byte-stream comparisons."""

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import bit_exact_attrib as attrib
from live_replay_check import menu_snapshot


class ReplayInputs(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name) / 'replays'
        self.guard = self.directory.with_suffix('.json')
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(contextlib.redirect_stdout(self.stdout))
        stack.enter_context(contextlib.redirect_stderr(self.stderr))
        stack.enter_context(mock.patch.object(attrib, 'GUARDRAILS', self.guard))
        stack.enter_context(mock.patch.dict(os.environ, {'GW2_REQUIRE_REPLAY_SNAPSHOT': ''}))

    def register(self):
        self.directory.mkdir()
        (self.directory / '100').write_bytes(b'example')
        (self.directory / 'MANIFEST.tsv').write_bytes(b'meta')
        self.record = attrib.corpus_record(self.directory)
        self.guard.write_text(json.dumps({'corpus': self.record}))

    def test_optional_rows_are_explicitly_skipped(self):
        self.assertEqual(menu_snapshot(self.directory), '')
        self.assertIn('SKIP frozen replay menu rows', self.stdout.getvalue())

    def test_required_rows_fail_before_launch(self):
        with self.assertRaises(FileNotFoundError):
            menu_snapshot(self.directory, required=True)
        os.environ['GW2_REQUIRE_REPLAY_SNAPSHOT'] = '1'
        with self.assertRaises(FileNotFoundError):
            menu_snapshot(self.directory)
        self.assertEqual(self.stdout.getvalue(), '')

    def test_snapshot_check_keeps_binary_stdout_clean(self):
        self.register()
        self.assertEqual(menu_snapshot(self.directory, required=True), str(self.directory))
        self.assertEqual(self.stdout.getvalue(), '')

    def test_supplied_snapshot_must_match_even_for_optional_rows(self):
        self.register()
        for name in ('100', 'MANIFEST.tsv'):
            path = self.directory / name
            saved = path.read_bytes()
            path.write_bytes(saved[::-1])
            with self.assertRaisesRegex(ValueError, 'inventory mismatch'):
                menu_snapshot(self.directory)
            path.write_bytes(saved)
        (self.directory / '101').write_bytes(b'extra')
        with self.assertRaisesRegex(ValueError, 'inventory mismatch'):
            menu_snapshot(self.directory)

    def test_stale_metadata_never_reports_a_match(self):
        self.register()
        self.record['count'] += 1
        self.guard.write_text(json.dumps({'corpus': self.record}))
        with self.assertRaisesRegex(ValueError, 'inventory mismatch'):
            menu_snapshot(self.directory)
        self.assertNotIn('语料一致', self.stderr.getvalue())
        self.assertEqual(self.stdout.getvalue(), '')


if __name__ == '__main__':
    unittest.main()

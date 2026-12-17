#!/usr/bin/env python3
"""Guard audited config type boundaries against unrelated new/load methods."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import global_triage as triage


class ConfigBoundary(unittest.TestCase):
    def test_owner_is_required_with_and_without_fn_indexes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'src').mkdir()
            files = {
                'graphwar_player_config': '// load and new are still missing\n',
                'axis_drawer': 'impl AxisDrawer {\n    pub fn new() {}\n    pub fn load() {}\n}\n',
            }
            for module, content in files.items():
                (root / 'src' / (module + '.rs')).write_text(content)
            index = {m: [(str(root / 'src' / (m + '.rs')), i, line)
                         for i, line in enumerate(s.splitlines(), 1)] for m, s in files.items()}
            fn_index = {m: triage._denom_fn_index(rows) for m, rows in index.items()}
            with patch.object(triage, 'REPO_ROOT', str(root)):
                for method in ('new', 'load'):
                    for args in ((), (fn_index, fn_index)):
                        self.assertEqual(triage._denom_ours_lookup(
                            'graphwar_player_config', method, index, index, *args), ('missing', ''))
                # Positive control: an original owner moved to another module still matches.
                path = root / 'src' / 'restored.rs'
                path.write_text('impl GraphwarPlayerConfig {\n    pub fn load() {}\n}\n')
                index['restored'] = [(str(path), i, line)
                                     for i, line in enumerate(path.read_text().splitlines(), 1)]
                self.assertEqual(triage._denom_ours_lookup(
                    'graphwar_player_config', 'load', index, index), ('elsewhere', 'src/restored.rs:2'))
                # An impl that has already closed is no ownership evidence for a free function.
                path.write_text('impl GraphwarPlayerConfig {}\npub fn load() {}\n')
                index['restored'] = [(str(path), i, line)
                                     for i, line in enumerate(path.read_text().splitlines(), 1)]
                self.assertEqual(triage._denom_ours_lookup(
                    'graphwar_player_config', 'load', index, index), ('missing', ''))


if __name__ == '__main__':
    unittest.main()

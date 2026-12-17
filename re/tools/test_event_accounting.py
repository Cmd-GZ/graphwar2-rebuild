#!/usr/bin/env python3
"""Keep inherent GraphwarEvent methods separate from serde trait methods."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import global_triage as triage


class EventBoundary(unittest.TestCase):
    def lookup(self, source, owner, operation, symbol):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'src').mkdir()
            path = root / 'src/graphwar_event.rs'
            path.write_text(source)
            lines = [(str(path), i, text) for i, text in enumerate(source.splitlines(), 1)]
            index = {'graphwar_event': lines}
            row = dict(ident=('graphwar_event', owner, operation), d=symbol)
            with patch.object(triage, 'REPO_ROOT', str(root)):
                names = {'graphwar_event': triage._denom_fn_index(lines)}
                plain = triage._denom_event_lookup(row, index, index, None, None)
                indexed = triage._denom_event_lookup(row, index, index, names, names)
                self.assertEqual(plain, indexed)
                return plain

    def test_same_names_distinct_owners(self):
        for op, kind in [('serialize', 'ser::Serialize'), ('deserialize', 'de::Deserialize')]:
            original = f'graphwar_event::GraphwarEvent::{op}'
            derived = f'graphwar_event::_::<impl serde::{kind} for graphwar_event::GraphwarEvent>::{op}'
            source = 'impl GraphwarEvent {\n    pub fn ' + op + '() {}\n}\n'
            self.assertEqual(self.lookup(source, 'GraphwarEvent', op, original),
                             ('own-module', 'src/graphwar_event.rs:2'))
            self.assertEqual(self.lookup(source, '_', op, derived), ('missing', ''))
            # A manual trait impl must not pass as an automatic derive.
            manual = f'impl {kind} for GraphwarEvent {{\n    fn {op}() {{}}\n}}\n'
            self.assertEqual(self.lookup(manual, '_', op, derived)[0], 'own-module')
            self.assertEqual(self.lookup(manual, 'GraphwarEvent', op, original), ('missing', ''))
            for combined, num in ((manual + source, 2), (source + manual, 5)):
                self.assertEqual(self.lookup(combined, '_', op, derived),
                                 ('own-module', f'src/graphwar_event.rs:{num}'))

    def test_other_owner_and_unscoped_function_are_not_constructor(self):
        op = 'make_new_connection_request_event'
        for prefix in ('impl Other {\n', 'impl GraphwarEvent {}\n'):
            result = self.lookup(prefix + f'fn {op}() {{}}\n', 'GraphwarEvent', op, op)
            self.assertEqual(result, ('missing', ''))


if __name__ == '__main__':
    unittest.main()

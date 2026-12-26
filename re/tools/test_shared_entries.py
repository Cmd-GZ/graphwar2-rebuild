"""Regression and negative controls for the shared F1 source audit."""
from collections import Counter
import unittest

import shared_entries as audit


class SharedChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.groups = audit.shared_groups(audit.fc.read_rows('fixtures/function_coverage.tsv'))
        cls.roles = list(audit.roles())

    def test_worker_is_the_connect_closure(self):
        rows = audit.audit(self.groups, self.roles)
        pair = {r[1]: r for r in rows if r[3] == 'GraphwarClientConnectionHandler::connect'}
        self.assertEqual({k: r[4] for k, r in pair.items()},
                         {'0x438880': 'closure', '0x45a340': 'method'})
        self.assertEqual(len({r[0] for r in pair.values()}), 1)
        wrong = [(a, p, 'retain' if a == '0x438880' else k, d, f)
                 for a, p, k, d, f in self.roles]
        with self.assertRaisesRegex(ValueError, '类型'):
            audit.audit(self.groups, wrong)

    def test_population(self):
        audit.check()
        data = audit.table(audit.OUT.name)
        self.assertEqual(len(self.groups), 32)
        self.assertEqual(Counter(r['role'] for r in data),
                         {'method': 20, 'generic': 65, 'closure': 23, 'fn-mut': 22,
                          'fn-once': 15, 'retain': 1, 'registration': 2})
        self.assertEqual({r['addr'] for r in data if r['conflict'] != '—'},
                         {'0x5005b0', '0x4dec00'})
        cross = [r for r in data if audit.Path(r['pin'].partition(':')[0]).name != r['location_module']]
        self.assertEqual(Counter(r['role'] for r in cross), {'fn-mut': 8, 'fn-once': 8})
        self.assertTrue(all(r['recorded_parent'].startswith('GraphwarSetupControl::') for r in cross))

    def test_duplicate_or_missing(self):
        records = [r for r in self.roles if r[0] != '0x444fd0']
        with self.assertRaisesRegex(ValueError, '0x444fd0'):
            audit.audit(self.groups, records)
        record, = [r for r in self.roles if r[0] == '0x444fd0']
        with self.assertRaisesRegex(ValueError, '0x444fd0'):
            audit.audit(self.groups, self.roles + [record])
        group = next(iter(self.groups.values()))
        with self.assertRaisesRegex(ValueError, '起点重复'):
            audit.audit({**self.groups, 'extra': group}, self.roles)

    def test_wrong_impl_or_moved_source(self):
        pin, = [k for k in self.groups if k.startswith('src/effect_drawer.rs:')]
        moved = {k: v for k, v in self.groups.items() if k != pin}
        moved['src/effect_drawer.rs:1'] = self.groups[pin]
        with self.assertRaisesRegex(ValueError, '无唯一'):
            audit.audit(moved, self.roles)
        for field, value in ((1, 'graphwar_plane::GraphwarPlane::ready'),
                             (3, 'graphwar_game_client.rs')):
            wrong = [r.copy() for r in self.groups[pin]]
            wrong[0][field] = value
            with self.assertRaisesRegex(ValueError, '类型'):
                audit.audit({**self.groups, pin: wrong}, self.roles)


if __name__ == '__main__':
    unittest.main()

"""Synthetic negative controls. No reference binaries are needed here."""
from dataclasses import replace
import unittest

from named_method_order import Method, collect, compare


class NamedOrderTests(unittest.TestCase):
    def setUp(self):
        self.key = ('module', 'Controller', 'process')
        self.row = dict(module='module', type='Controller', method='process', x86_addr='0x100',
                        src_file='src/module.rs', src_line='9', src_col='3')
        self.landings = {256: ['0x100', 'module.rs::Controller::process', '', '', 'src/inlined.rs',
                               'src/module.rs:80', 'F1', '', 'name-other', 'ok']}
        self.src = {self.key: [80]}
        self.raw = [{256: 20}, {256: {('src/module.rs', 9, 3), ('src/inlined.rs', 1, 1)}},
                    {self.key: [512]}, {512: {('src/module.rs', 9, 3)}},
                    {self.key: [768]}, {768: {('src/module.rs', 9, 3)}}]

    def scan(self):
        return collect([self.row], self.landings, self.src, self.raw)

    def test_only_local_columns_and_unambiguous_live_bodies(self):
        (m,), excluded = self.scan()
        self.assertFalse(excluded)
        self.assertTrue(m.windows_agrees)
        self.assertEqual((m.locations, m.rebuilt), (((9, 3),), 80))
        self.raw[3][512] = {('src/module.rs', 9, 4)}
        with self.assertRaisesRegex(ValueError, 'Android'):
            self.scan()
        self.raw[3][512] = {('src/module.rs', 9, 3)}
        self.src[self.key].append(88)
        with self.assertRaisesRegex(ValueError, 'source bodies'):
            self.scan()
        self.src[self.key] = [88]
        with self.assertRaisesRegex(ValueError, 'stale landing'):
            self.scan()
        self.src[self.key] = [80]
        self.landings[256][1] = 'module.rs::Other::process'
        with self.assertRaisesRegex(ValueError, 'stale landing'):
            self.scan()

    def test_known_limits_are_reported(self):
        for column, value, reason in (('type', '', 'nested-or-no-owner'),
                                      ('method', 'process::{{closure}}', 'nested-or-no-owner'),
                                      ('src_file', 'src/inlined.rs', 'foreign-anchor')):
            bad = dict(self.row, **{column: value})
            ok, (skip,) = collect([bad], self.landings, self.src, self.raw)
            self.assertFalse(ok)
            self.assertEqual(skip['reason'], reason)
        self.raw[2][self.key] = [512, 512]
        self.assertEqual(self.scan()[1][0]['reason'], 'android-name-not-unique-or-absent')
        self.raw[0].clear()
        self.assertEqual(self.scan()[1][0]['reason'], 'no-linux-fde')
        with self.assertRaisesRegex(ValueError, 'Duplicate outer'):
            collect([self.row, self.row], self.landings, self.src, self.raw)

    def test_windows_is_an_independent_observation(self):
        self.raw[5][768] = {('src/module.rs', 9, 5)}
        (m,), _ = self.scan()
        self.assertFalse(m.windows_agrees)
        self.raw[5].clear()
        (m,), _ = self.scan()
        self.assertIsNone(m.windows)

    def test_do_not_order_ties_intersections_or_different_owners(self):
        m = Method('m', 'A', 'new', 1, 2, 3, ((1, 5), (3, 7)), ((1, 5), (3, 7)), 100)
        later = replace(m, name='process', locations=((4, 2),), win_locations=(), rebuilt=60)
        other_owner = replace(later, owner='B')
        other_file = replace(later, module='n')
        counts, inv = compare([later, other_owner, m, other_file])
        self.assertEqual(counts['disjoint'], 1)
        self.assertEqual(counts['also_windows'], 0)
        self.assertEqual(inv, [(m, later)])
        for line, expected in [(1, 'tied'), (2, 'overlap'), (3, 'overlap')]:
            counts, inv = compare([m, replace(later, locations=((line, 12),))])
            self.assertEqual(counts[expected], 1)
            self.assertFalse(inv)


if __name__ == '__main__':
    unittest.main()

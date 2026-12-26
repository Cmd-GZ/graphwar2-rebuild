"""Require original module paths while retaining a reader for historical layouts."""
import unittest

from gdext_symbols import BACKEND_SUBSCRIBE, backend_subscriptions, nm_functions
from gdext_symbols import INIT, player_binding, player_free_symbols, player_initializers


class PlayerBinding(unittest.TestCase):
    def test_backend_callback_abi(self):
        stem = BACKEND_SUBSCRIBE
        owner = '::GraphwarPlayScreenControl>::new::'
        generic = [(i + 1, stem + '::<<gw2_rebuild' + owner + '{closure#%d}>' % i) for i in range(2)]
        noise = [(4, stem + '_with_id'), (5, stem + '::<Other>'), (6, 'drop_glue::<' + stem + '>')]
        shared = list(nm_functions(['000a t ' + stem, '000b d ' + stem, '    U unrelated']))
        self.assertEqual(backend_subscriptions(generic + noise, owner, 2), ([1, 2], False))
        self.assertEqual(backend_subscriptions(shared + noise, owner, 2), ([10], True))
        for invalid in ([], generic[:1], generic + shared, shared + [(11, stem)]):
            with self.subTest(invalid=invalid), self.assertRaises(AssertionError):
                backend_subscriptions(invalid + noise, owner, 2)

    def test_shared_free_needs_a_registered_peer_with_the_surviving_name(self):
        rows = {c: {'free': 1} for c in ('AxisDrawer', 'GraphwarAdSwitch', 'PlayerShowcase')}
        rows['Other'] = {'free': 2}
        owners = {c: 'crate::' + c for c in rows}
        prefix = 'godot_core::registry::callbacks::free::<crate::'
        symbols = {prefix + 'AxisDrawer>': {1}, prefix + 'Other>': {2}}
        player_free_symbols(symbols, owners, rows)
        for bad in ({}, {prefix + 'AxisDrawer>': {1}},
                    {prefix + 'Other>': {2}},
                    {**symbols, prefix + 'PlayerShowcase>': {3}}):
            with self.subTest(bad=bad), self.assertRaises(AssertionError):
                player_free_symbols(bad, owners, rows)
        for pc in (2, 3):
            with self.subTest(pc=pc), self.assertRaises(AssertionError):
                player_free_symbols(symbols, owners, {**rows, 'PlayerShowcase': {'free': pc}})

    def test_init_array_keeps_order_and_requires_all_symbols(self):
        entries = list(reversed(range(48)))
        symbols = {'gw2_rebuild::root' + INIT: set(entries), 'other::root' + INIT: {77}}
        self.assertEqual(player_initializers(symbols, [77, *entries]), entries)
        for invalid in (entries[1:], entries[:-1] + [1], [*entries, 0]):
            with self.assertRaises(ValueError):
                player_initializers(symbols, invalid)

    def resolve(self, outer, inner, *, allow_nested=False):
        root = 'gw2_rebuild::mod1'
        symbols = {root + INIT: outer, root + '::node_class' + INIT: inner,
                   'gw2_rebuild::mod10' + INIT: {1, 2, 3, 4}}
        return player_binding(symbols, 'mod1', 'Root', 1, allow_nested=allow_nested)

    def test_current_player_needs_all_initializers_in_the_original_module(self):
        every = {1, 2, 3, 4}
        self.assertEqual(self.resolve(every, set()), ('gw2_rebuild::mod1::Root', every))
        for mask in range(15):
            outer = {pc for pc in every if mask & (1 << (pc - 1))}
            with self.subTest(outer=outer), self.assertRaises(AssertionError):
                self.resolve(outer, every - outer)
        root = 'gw2_rebuild::mod1'
        folded = {root + INIT: every, root + '::extra' + INIT: {1}}
        with self.assertRaises(AssertionError):
            player_binding(folded, 'mod1', 'Root', 1)

    def test_historical_binding_follows_the_struct(self):
        all_pcs = {1, 2, 3, 4}
        outer = 'gw2_rebuild::mod1::Root'
        inner = 'gw2_rebuild::mod1::node_class::Root'
        for pcs, owner in [(set(), inner), ({1}, outer), ({2, 3, 4}, inner), (all_pcs, outer)]:
            with self.subTest(pcs=pcs):
                self.assertEqual(self.resolve(pcs, all_pcs - pcs, allow_nested=True), (owner, all_pcs))

    def test_rejects_missing_extra_or_duplicate_initializers(self):
        for a, b in [({2, 3}, {4, 5}), ({1}, {2, 3}), ({1}, {2, 3, 4, 5}),
                     ({1, 2}, {1, 3}), ({1, 2}, {2, 3})]:
            with self.subTest(outer=a, inner=b), self.assertRaises(AssertionError):
                self.resolve(a, b, allow_nested=True)


if __name__ == '__main__':
    unittest.main()

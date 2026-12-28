"""Require original module paths while retaining a reader for historical layouts."""
import unittest

from gdext_symbols import BACKEND_SUBSCRIBE, backend_subscriptions, nm_functions
from gdext_symbols import profile_buttons, profile_saves, profile_setters
from gdext_symbols import INIT, player_binding, player_free_symbols, player_initializers


class PlayerBinding(unittest.TestCase):
    def test_profile_buttons(self):
        owner = '<gw2_rebuild::graphwar_player_screen_control::GraphwarPlayerScreenControl>::'
        pcs = dict(skin=7, face=9, hat=11)
        methods = [(pc, f'{owner}{key}_button_pressed') for key, pc in pcs.items()]
        thunks = [(pc, f'<x::PlayerScreenHost>::{key.upper()}_PRESSED::closure>::call_once')
                  for key, pc in pcs.items()]
        for family, valid, wrong in (('local', methods, thunks), ('file', thunks, methods),
                                     ('slice', thunks, methods)):
            self.assertEqual(profile_buttons(valid, family), pcs)
            for bad in (valid[1:], valid + valid[:1], valid + wrong[:1], wrong,
                        [(pcs['face'], valid[0][1]), *valid[1:]]):
                with self.subTest(bad=bad, family=family), self.assertRaises(AssertionError):
                    profile_buttons(bad, family)
        with self.assertRaises(AssertionError):
            profile_buttons(thunks, 'unknown')

    def test_profile_setters(self):
        base = '<gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig>::set_'
        host = 'gw2_rebuild::graphwar_player_config::godot_host::GodotPlayerConfigFile'
        pcs = dict(skin=7, face=9, hat=11)
        for suffix, family in (('', 'local'), (f'::<{host}>', 'file'), (f'::<{host}, &str>', 'slice')):
            rows = [(pc, base + part + suffix) for part, pc in pcs.items()]
            self.assertEqual(profile_setters(rows), (pcs, family))
            for bad in (rows[1:], rows + rows[:1], rows + [(17, base + 'skin::<Other>')],
                        [(9, rows[0][1]), *rows[1:]], [(7, base + 'skin::<Other>'), *rows[1:]]):
                with self.subTest(bad=bad), self.assertRaises(AssertionError):
                    profile_setters(bad)
        rows = [(pc, f'{base}{part}::<{host}, &str>') for part, pc in pcs.items()]
        for mixed in ([(7, base + 'skin'), *rows[1:]],
                      [(7, base + f'skin::<{host}>'), *rows[1:]]):
            with self.subTest(mixed=mixed), self.assertRaises(AssertionError):
                profile_setters(mixed)

    def test_profile_saves(self):
        save = '<gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig>::save'
        file = save + '::<gw2_rebuild::graphwar_player_config::godot_host::GodotPlayerConfigFile>'
        old = file.replace('::graphwar_player_config::godot_host', '::_scaffold::player_config_file::godot_host')
        screen = save + '::<gw2_rebuild::graphwar_player_screen_control::live::GodotPlayerScreenHost>'
        self.assertEqual(profile_saves([(5, save)]), (5, [5], True))
        self.assertEqual(profile_saves([(5, file)]), (5, [5], False))
        self.assertEqual(profile_saves([(5, old), (3, screen)]), (5, [3, 5], False))
        for bad in ([], [(5, save + '_to')], [(5, screen)], [(5, save), (6, screen)], [(5, save), (6, save)],
                    [(5, save), (5, file)], [(5, old), (5, screen)], [(5, old), (6, file)], [(5, file), (6, screen)],
                    [(5, file), (7, save + '::<Fake>')], [(5, file.replace('godot_host', 'unrelated'))]):
            with self.subTest(bad=bad), self.assertRaises(AssertionError):
                profile_saves(bad)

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

import unittest
from types import SimpleNamespace

from macos_closures import cell, references

PATH = '<graphwarrust::sample::Owner>::same'
KEY = 'sample::Owner::same'


class Parents(unittest.TestCase):
    def test_folded_and_repeated_instantiations(self):
        image = SimpleNamespace(names={
            f'<HashMap>::retain::<{PATH}::{{closure#1}}>': {4, 1},
            f'<Vec>::retain::<{PATH}::{{closure#0}}>': {4},
            f'<Map<{PATH}::{{closure#1}},{PATH}::{{closure#8}}>>::next': {7},
        })
        refs, methods, top = references(image)
        self.assertEqual(cell(refs[KEY]), '0:0x4;1:0x1,0x4,0x7;8:0x7')
        self.assertFalse(methods or top)

    def test_direct_closure_and_method_are_independent(self):
        refs, methods, top = references(SimpleNamespace(names={
            PATH: {4}, PATH + '::{closure#0}': {8},
            '<graphwarrust::sample::Other>::same::{closure#0}': {6},
        }))
        self.assertEqual(methods, {KEY})
        self.assertEqual(top, {KEY, 'sample::Other::same'})
        self.assertEqual(refs[KEY], {0: {8}})

    def test_do_not_infer_from_types_or_trait_calls(self):
        refs, _, top = references(SimpleNamespace(names={
            '<graphwarrust::sample::Owner as Interface>::same::{closure#0}': {1},
            '<Vec<graphwarrust::sample::Owner>>::same::{closure#0}': {2},
            'graphwarrust::sample::same::{closure#0}': {3},
            PATH + '::{closure#x}': {4}, PATH.replace('graphwarrust', 'other') + '::{closure#0}': {5},
        }))
        self.assertFalse(refs or top)


if __name__ == '__main__':
    unittest.main()

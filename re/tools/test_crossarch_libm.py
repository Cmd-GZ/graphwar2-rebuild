#!/usr/bin/env python3
"""Regression tests for the *probe*, independent of any game installation."""
import math
import unittest
from unittest.mock import patch

import crossarch_emu as ce
import crossarch_funcs as cf


class Perturbation(unittest.TestCase):
    def test_sin_of_signed_zero_in_both_directions(self):
        for zero in (0.0, -0.0):
            for k, word in ((1, 1), (-1, 0x8000000000000001), (0, ce.bits(zero))):
                with self.subTest(zero=zero, direction=k):
                    self.assertEqual(ce.bits(ce.libm_perturb(k)['sin'](zero)), word)

    def test_values_on_each_side_and_crossing_zero(self):
        for k in (-1, 1):
            lib = ce.libm_perturb(k)
            for value in (0.5, -0.5):
                expected = math.nextafter(ce.libm()['sin'](value), math.copysign(math.inf, k))
                self.assertEqual(ce.bits(lib['sin'](value)), ce.bits(expected))
            self.assertIs(lib['sqrt'], ce.libm()['sqrt'])
        self.assertEqual(ce.bits(ce.libm_perturb(-2)['sin'](ce.unhexb('1'))), 0x8000000000000001)

    def test_preserve_nonfinite_outputs_and_base_dispatch(self):
        with patch.object(ce, 'libm', return_value={'sin': lambda x: x}):
            for value in (math.inf, -math.inf, ce.unhexb('fff8000000000242')):
                for k in (-1, 1):
                    self.assertEqual(ce.bits(ce.libm_perturb(k)['sin'](value)), ce.bits(value))
            self.assertEqual(ce.bits(ce.libm()['sin'](0.0)), 0)

    def test_rank_and_non_numeric_mismatches(self):
        self.assertEqual(cf.ulp_span('8000000000000001', '0000000000000001'), 2)
        self.assertEqual(cf.ulp_span(ce.hexb(-0.), ce.hexb(0.)), 0)
        self.assertNotEqual(cf.describe_divergence(ce.hexb(-0.), ce.hexb(0.)), 'identical')
        self.assertEqual(cf.describe_divergence('', 'a,b'), 'point-count 0 vs 1')
        self.assertEqual(cf.describe_divergence('a,b', 'a'), 'field-count 2 vs 1')
        self.assertIsNone(cf.ulp_span(ce.hexb(math.nan), ce.hexb(-math.nan)))
        self.assertIn('不可比', cf.describe_divergence(
            'fff8000000000000,3ff0000000000000', '7ff8000000000000,3ff0000000000001'))
        self.assertNotEqual(cf.compare_outputs({'out': 'abc', 'extra': 1},
                                               {'out': 'abc', 'extra': 2}), 'identical')

    def test_baseline_nan_sign_is_not_an_effect_of_perturbation(self):
        with (patch.object(ce, 'A64'), patch.object(ce, 'X86'),
              patch.object(cf, 'run_case_a64', return_value=dict(out='7ff8000000000000', extra=2)),
              patch.object(cf, 'run_case_x86', return_value=dict(out='fff8000000000000', extra=2))):
            probe, = cf.run_libm_probe([dict(id='F5', kind='eval')], {'F5': [('invalid',)]})
            self.assertNotEqual(probe['base'], 'identical')
            self.assertEqual((probe['plus1'], probe['minus1'], probe['sensitive']),
                             ('identical', 'identical', 'no'))


if __name__ == '__main__':
    unittest.main()

"""Counterexamples for particle constructor, group and source-order evidence."""

from unittest import TestCase
from unittest.mock import patch

import effect_drawer_groups as groups
from effect_process_scene import constructor


class DrawerSignatures(TestCase):
    def test_runtime_sampler_is_not_by_value(self):
        for scope in ("", "particles::"):
            base = f" <gw2_rebuild::effect_drawer::{scope}EffectData>::new"
            borrowed = "010a t" + base + "::<&mut rand::random<f64>>"
            by_value = "010b t" + base + "::<rand::random<f64>>"
            direct = "010c t" + base
            self.assertEqual(constructor([by_value, borrowed]), 0x10A)
            self.assertEqual(constructor([by_value, direct]), 0x10C)
            for rows in ([by_value], [borrowed, direct], [direct + ".llvm.123"]):
                with self.assertRaises(ValueError):
                    constructor(rows)

    def test_matching_relative_gaps_do_not_fix_absolute_labels(self):
        before = "Xs1_ Ms0_ Msc_ Msc_ Msc_ Msd_ Xsm_ Xso_".split()
        after = "Xs3_ Ms0_ Mse_ Mse_ Mse_ Msf_ Xso_ Xsq_".split()
        self.assertEqual(groups.relative(before), groups.relative(after))
        after[4] = "-"
        self.assertNotEqual(groups.relative(before), groups.relative(after))
        after[4] = "runtime.M"
        self.assertNotEqual(groups.relative(before), groups.relative(after))

    def test_inline_observation_is_scoped_to_its_module(self):
        with patch.object(
            groups, "class_marks", return_value={groups.OWNER: ("X", "Ms1_")}
        ):
            raw = "000 t _RNCNvMNtNtCs7_6sample13effect_drawer7runtimeNtB6_12EffectDrawer15add_new_effects0"
            self.assertEqual(groups.labels(raw, "sample")[3], "runtime.M")
            self.assertEqual(groups.labels(raw, "other")[3], "-")
            for other in (
                raw.replace("7runtime", ""),
                raw.replace("NvM", "NvMs_"),
                raw.replace("15add_new_effects", "11step_effect"),
            ):
                with self.assertRaises(ValueError):
                    groups.labels(raw + "\n" + other, "sample")

    def test_ambiguous_position_or_pair_swap_fails(self):
        rows = [(i, 1) for i in range(1, 18)]
        with patch.object(
            groups.bs, "elf_locations", return_value={groups.MODULE: rows}
        ):
            for order in (
                [*groups.KEYS[:-1], groups.KEYS[0]],
                [groups.KEYS[1], groups.KEYS[0], *groups.KEYS[2:]],
            ):
                with (
                    patch.object(groups, "position", side_effect=order),
                    self.assertRaises(ValueError),
                ):
                    groups.order("candidate", [], None)


if __name__ == "__main__":
    from unittest import main

    main()
